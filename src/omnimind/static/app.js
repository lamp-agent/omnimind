'use strict';

// File names, metadata, and all strings from the API are plain text.
const $ = (id) => document.getElementById(id);

// Only the locale is persisted. Capture labels from static HTML before rendering user data.
const localeKey = 'omnimind.locale';
let locale = 'zh-CN';
try {
  if (localStorage.getItem(localeKey) === 'en') locale = 'en';
} catch {
  /* Storage can be disabled by the browser. */
}
const t = (zh, en) => (locale === 'en' ? en : zh);
const labels = Array.from(document.querySelectorAll('[data-en]'), (node) => [node, node.textContent]);
const controls = Array.from(document.querySelectorAll('[data-en-label]'), (node) => [
  node,
  node.getAttribute('aria-label'),
  node.title,
]);
function localizeControls() {
  document.documentElement.lang = locale;
  for (const [node, zh] of labels) node.textContent = t(zh, node.dataset.en);
  for (const [node, zh, title] of controls) {
    node.setAttribute('aria-label', t(zh, node.dataset.enLabel));
    if (title) node.title = t(title, node.dataset.enTitle || node.dataset.enLabel);
  }
  const toggle = $('language');
  const languageName = toggle.querySelector('span');
  toggle.title = t('Switch to English', '切换到中文');
  toggle.setAttribute('aria-label', toggle.title);
  languageName.lang = t('en', 'zh-CN');
  languageName.textContent = t('EN', '中文');
  $('filter').placeholder = t('筛选文件名、标签…', 'Filter by file name or tag…');
  $('lookupTags').placeholder = t('例如 Model-X, v2', 'e.g. Model-X, v2');
  $('quoteVoice').placeholder = t('例如「旁白」或「Lin Chen」', 'e.g. Narrator or Lin Chen');
  $('ticketField').placeholder = t('默认查处理办法', 'e.g. Remedy');
  $('policyDepartment').placeholder = t('研发部', 'Engineering');
  $('policyField').placeholder = t('住宿上限', 'Lodging limit');
  $('firstEvent').placeholder = t('例如，红色画面', 'e.g. red scene');
  $('thenEvent').placeholder = t('例如，蓝色画面', 'e.g. blue scene');
  $('groupControl').title = t(
    '每份资料仅显示最相关的片段',
    'Show only the best matching segment per file',
  );
}

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (key.startsWith('on')) node.addEventListener(key.slice(2), value);
    else if (key === 'class') node.className = value;
    else if (key in node && !key.startsWith('aria')) node[key] = value;
    else node.setAttribute(key, value);
  }
  node.append(...children.filter((x) => x != null));
  return node;
}
function icon(name) {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  const use = document.createElementNS(svg.namespaceURI, 'use');
  use.setAttribute('href', '#i-' + name);
  svg.append(use);
  svg.setAttribute('aria-hidden', 'true');
  return svg;
}
document.querySelectorAll('[data-icon]').forEach((n) => n.prepend(icon(n.dataset.icon)));
function btn(label, title, symbol, fn, css = 'button quiet') {
  return el(
    'button',
    { type: 'button', title, 'aria-label': title, class: css, onclick: fn },
    symbol ? icon(symbol) : null,
    label,
  );
}
const div = (css, ...nodes) => el('div', { class: css }, ...nodes);
const small = (text) => el('span', { class: 'muted' }, text);
const label = (title, input) => el('label', {}, el('span', {}, title), input);
const enc = encodeURIComponent;
function modalityNames() {
  return {
    text: t('文档', 'Document'),
    pdf: 'PDF',
    image: t('图片', 'Image'),
    audio: t('音频', 'Audio'),
    video: t('视频', 'Video'),
  };
}
let names = modalityNames();
const typeOf = (doc) => (Object.hasOwn(names, doc.modality) ? doc.modality : 'text');
const badge = (doc) => el('span', { class: 'badge ' + typeOf(doc) }, icon(typeOf(doc)));
const size = (n) =>
  n < 1024
    ? n + ' B'
    : n < 1048576
      ? (n / 1024).toFixed(1) + ' KB'
      : n < 1073741824
        ? (n / 1048576).toFixed(1) + ' MB'
        : (n / 1073741824).toFixed(1) + ' GB';
function localDate(value) {
  const date = new Date(value);
  return Number.isNaN(+date) ? '' : date.toLocaleDateString(locale);
}
const count = (n) => (n || 0).toLocaleString(locale);
const segmentCount = (n) => count(n) + t(' 个片段', n === 1 ? ' segment' : ' segments');
const fileCount = (n) => count(n) + t(' 份文件', n === 1 ? ' file' : ' files');
function clock(value) {
  return scopedSearch.timeString(Math.max(0, Number(value) || 0), true);
}
function where(hit) {
  if (hit.start != null) return clock(hit.start) + (hit.end != null ? ' – ' + clock(hit.end) : '');
  if (hit.page != null) return t('第 ' + hit.page + ' 页', 'Page ' + hit.page);
  return '';
}
const state = {
  token: '',
  status: null,
  collections: [],
  files: [],
  scope: '',
  view: new URLSearchParams(location.search).has('chat') ? 'chat' : 'explore',
  action: 'find',
  media: null,
  related: null,
  fileType: '',
  fileTags: [],
  uploading: false,
};
const chat = { turns: [], sources: [], task: null, stale: false };
const canReview = () => state.status?.perception === true;
const reviewable = (doc) => ['image', 'pdf', 'audio', 'video'].includes(doc.modality);
const allowedCollections = () => {
  const allowed = state.status?.allowed_collections;
  return Array.isArray(allowed) ? allowed : null;
};
function newCollections() {
  const allowed = allowedCollections();
  if (!allowed) return null;
  const existing = new Set(state.collections.map((c) => c.name));
  return allowed.filter((name) => !existing.has(name));
}
const hasChat = () =>
  !!(chat.turns.length || chat.sources.length || chat.task || $('chatQuery').value);
const canWrite = () => !!state.status?.write && allowedCollections()?.length !== 0;
const inTour = () => state.status?.tour === true && state.status.write === false;
const restricted = () => !state.status;
const scopeName = () => state.scope || t('全部知识库', 'All collections');
const inScope = () => state.files.filter((file) => !state.scope || file.collection === state.scope);
const collArg = () => (state.scope ? { collection: state.scope } : {});
const fileUrl = (file) => '/api/documents/' + enc(file.document_id || file.id) + '/content';
const errorText = (error) =>
  error instanceof TypeError
    ? t('连接失败，请检查服务是否可用。', 'Unable to connect. Check that the service is running.')
    : error.message;
let searchJob;
let lastResults = null;
let detailsJob;
let refreshJob;
let noticeTimeout;
const sourceTools = createSourceTools({
  t,
  el,
  div,
  btn,
  small,
  api,
  enc,
  loadPreview,
  localDate,
  size,
  count,
  details,
});
const scopedSearch = createScopedSearch({
  $,
  t,
  el,
  div,
  btn,
  small,
  details,
  lookupSource,
  reviewMatchesSelection,
  notify,
  count,
});
function notify(message) {
  clearTimeout(noticeTimeout);
  $('notice').textContent = message;
  $('notice').hidden = false;
  noticeTimeout = setTimeout(() => ($('notice').hidden = true), 3200);
}

async function api(path, options = {}, raw = false) {
  // Tokens stay in memory. No URL parameters, external origins, redirects, or storage.
  const headers = new Headers();
  if (state.token) headers.set('Authorization', 'Bearer ' + state.token);
  if (options.json) {
    headers.set('Content-Type', 'application/json');
    options.body = JSON.stringify(options.json);
    delete options.json;
  }
  const res = await fetch(path, { ...options, headers, cache: 'no-store', redirect: 'error' });
  if (!res.ok) {
    if (!options.signal?.aborted && (res.status === 401 || res.status === 403)) {
      if (options.signal && options.signal === detailsJob?.signal) accessChanged(res.status);
      if (hasChat()) {
        clearChat();
        notify(
          t(
            '授权已变化，对话已清空。请检查连接设置。',
            'Access changed. Chat cleared. Check connection settings.',
          ),
        );
      }
      if (lastResults?.withAttachments || lastResults?.pages || scopedResults()) {
        clearReview();
        $('drawer').close();
        resetSearch();
        notify(t('授权已变化，请重新检索。', 'Access changed. Please search again.'));
      } else if (reviewItems.size) {
        clearReview();
        notify(t('授权已变化，已清空所选证据。', 'Access changed. Selection cleared.'));
      }
    }
    const body = await res.json().catch(() => ({}));
    const detail = typeof body.detail === 'string' ? body.detail : '';
    const message =
      {
        401: t('请检查访问令牌。', 'Check your access token.'),
        403: t('当前身份没有操作权限。', 'Your account does not have permission to do this.'),
        404: t('找不到该资源，请刷新后重试。', 'Resource not found. Refresh and try again.'),
        413: t('文件超出服务限制。', 'This file exceeds the upload limit.'),
        429: t('请求过于频繁，请稍后重试。', 'Too many requests. Please try again shortly.'),
      }[res.status] ||
      detail ||
      t('请求未完成 (HTTP ', 'Request failed (HTTP ') + res.status + ')';
    const err = new Error(message);
    err.status = res.status;
    throw err;
  }
  if (raw) return res;
  return res.status === 204 ? null : res.json();
}

function navOpen(value) {
  $('sidebar').classList.toggle('open', value);
  $('veil').hidden = !value;
  $('main').inert = value;
  $('menu').setAttribute('aria-expanded', value);
  if (value) $('closeNav').focus();
}
$('menu').onclick = () => navOpen(true);
$('veil').onclick = $('closeNav').onclick = () => navOpen(false);
window.matchMedia('(min-width: 821px)').addEventListener('change', () => navOpen(false));
document.addEventListener('keydown', (e) => {
  if ($('modal').open || $('drawer').open) return;
  if (e.key === 'Escape') navOpen(false);
  if (
    e.altKey &&
    !e.ctrlKey &&
    !e.metaKey &&
    !e.shiftKey &&
    !e.isComposing &&
    !e.repeat &&
    e.key.toLowerCase() === 'o'
  ) {
    e.preventDefault();
    openCitation();
    return;
  }
  if (
    ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') ||
    (e.key === '/' && !['INPUT', 'TEXTAREA', 'SELECT'].includes(e.target.tagName))
  ) {
    e.preventDefault();
    navOpen(false);
    if (state.view !== 'explore') changeView('explore');
    focusQuery();
  }
});

function switchCollection(name) {
  navOpen(false);
  if (name === state.scope) return;
  function change() {
    clearReview();
    state.scope = name;
    clearChat();
    if (state.action === 'perceive' && state.related) setMedia(null);
    clearFileFilters();
    navigation();
    window.scrollTo(0, 0);
    if (state.view === 'library') renderFiles();
    else if (state.view === 'chat') $('chatQuery').focus();
    else if (state.action === 'find' && $('searchView').classList.contains('active')) submit();
    else home();
  }
  if (!hasChat()) return change();
  const target = name || t('全部知识库', 'All collections');
  const cancel = t('取消', 'Cancel');
  const proceed = t('清空并切换', 'Clear and switch');
  showModal(
    t('切换知识库', 'Switch collections'),
    div(
      'modal-body',
      el(
        'p',
        {},
        t(
          `切换到「${target}」会清空此标签页的对话和草稿。是否继续？`,
          `Switching to “${target}” will clear this tab’s chat and draft. Continue?`,
        ),
      ),
      div(
        'actions',
        btn(cancel, cancel, null, () => $('modal').close()),
        btn(
          proceed,
          proceed,
          null,
          () => {
            $('modal').close();
            change();
          },
          'button destructive',
        ),
      ),
    ),
  );
}

function navigation() {
  $('searchView').hidden = state.view !== 'explore';
  $('searchTitle').hidden = inTour();
  $('tour').hidden = $('tourReturn').hidden = !inTour();
  $('chatView').hidden = state.view !== 'chat';
  $('filesView').hidden = state.view !== 'library';
  updateReviewTray();
  const s = state.status;
  $('perceive').hidden = !canReview();
  $('search').classList.toggle('with-perception', canReview());
  if (!canReview() && state.action === 'perceive') {
    state.action = 'find';
    setMedia(null);
  }
  $('tenant').textContent = s?.tenant || t('连接设置', 'Connection settings');
  $('status').textContent = s
    ? (s.write ? t('可读写', 'Editor') : t('只读', 'Reader')) + ' · ' + segmentCount(s.segments)
    : t('未连接', 'Offline');
  $('status').classList.toggle('ok', !!s);
  $('identity').title = t('连接设置', 'Connection settings');
  $('identity').setAttribute('aria-label', t('连接设置', 'Connection settings'));
  $('import').hidden = !canWrite();
  $('newShelf').hidden = !canWrite() || newCollections()?.length === 0;
  $('fileCount').textContent = s ? count(s.documents) : '';
  $('location').textContent = $(state.view).querySelector('span').textContent;
  $('scope').textContent = scopeName();
  $('scope').title = scopeName();
  for (const section of ['explore', 'chat', 'library']) {
    $(section).setAttribute('aria-current', section === state.view ? 'page' : 'false');
  }
  const shelves = [{ name: '', documents: s?.documents }, ...state.collections];
  $('shelves').replaceChildren(
    ...shelves.map((c) => {
      const name = c.name || t('全部知识库', 'All collections');
      const b = btn(null, name, c.name ? 'folder' : 'stack', () => switchCollection(c.name), 'shelf');
      b.append(
        el('span', { class: 'truncate' }, name),
        el('span', { class: 'count' }, s ? count(c.documents) : ''),
      );
      b.setAttribute('aria-current', c.name === state.scope ? 'true' : 'false');
      return b;
    }),
  );
}

async function refresh() {
  clearReview();
  refreshJob?.abort();
  const job = (refreshJob = new AbortController());
  try {
    const [status, collections, files] = await Promise.all(
      ['status', 'collections', 'documents'].map((path) =>
        api('/api/' + path, { signal: job.signal }),
      ),
    );
    if (job.signal.aborted) return;
    const changed = state.status && accessContext(state.status) !== accessContext(status);
    const lostScope = state.scope && !collections.some((c) => c.name === state.scope);
    Object.assign(state, { status, collections, files });
    if (lostScope) state.scope = '';
    if (changed || lostScope) {
      clearChat();
      clearFileFilters();
    }
    navigation();
    if (state.view === 'explore') home();
    else if (state.view === 'chat') renderChat();
    else renderFiles();
    openPendingCitation();
  } catch (err) {
    if (job.signal.aborted) return;
    Object.assign(state, { status: null, collections: [], files: [], scope: '' });
    clearFileFilters();
    clearChat();
    navigation();
    resetSearch();
    $('documents').replaceChildren();
    $('stats').replaceChildren();
    $('types').replaceChildren();
    const message = div(
      'placeholder',
      icon('key'),
      el('b', {}, t('连接知识库', 'Connect to your library')),
      small(errorText(err)),
      btn(
        t('连接设置', 'Connection settings'),
        t('连接设置', 'Connection settings'),
        'gear',
        connect,
        'button outline',
      ),
    );
    $({ explore: 'output', chat: 'chatLog', library: 'documents' }[state.view]).replaceChildren(
      message,
    );
    if (err.status === 401 && !$('modal').open) connect();
  }
}
function changeView(view) {
  navOpen(false);
  if (view !== 'chat') closeHistory();
  if ((state.view === 'chat') !== (view === 'chat'))
    history.replaceState(null, '', view === 'chat' ? '/?chat' : '/');
  state.view = view;
  navigation();
  resetSearch();
  window.scrollTo(0, 0);
  if (restricted()) {
    refresh();
    return;
  }
  if (view === 'explore') home();
  else if (view === 'chat') renderChat();
  else renderFiles();
}
$('explore').onclick = () => changeView('explore');
$('chat').onclick = () => changeView('chat');
$('library').onclick = () => changeView('library');
$('refresh').onclick = refresh;

// The demo shares the ordinary search form. No example runs until the reader chooses it.
for (const button of $('tour').querySelectorAll('[data-tour]')) {
  button.onclick = () => {
    if (!inTour() || state.view !== 'explore') return;
    const example = button.dataset.tour;
    const query = {
      attachments: t('声音展览', 'Sound exhibition'),
      pages: 'Last admission',
      quotes: t('青绿波纹', 'Teal ripples'),
      ask: t('潮汐声音展在哪里？', 'Where is the Tide sound exhibit?'),
    }[example];
    state.action = example === 'ask' ? 'ask' : 'find';
    $('mode').value = example === 'ask' ? 'hybrid' : example;
    $('query').value = query;
    if (example === 'quotes') {
      $('lookupTags').value = '';
      scopedSearch.resetQuotes('subtitle');
    }
    setMedia(null);
    submit('', example);
    $('tourBack').focus({ preventScroll: true });
  };
}
$('tourBack').onclick = () => {
  if (!inTour()) return;
  const example = $('tourBack').dataset.example;
  if (example) {
    state.action = 'find';
    $('mode').value = 'hybrid';
    $('query').value = '';
    setMedia(null);
  }
  home();
  const origin =
    $('tour').querySelector('[data-tour="' + example + '"]') || $('tour').querySelector('button');
  origin.focus({ preventScroll: true });
  window.scrollTo(0, 0);
};

function dialogHeader(modal, title) {
  return div(
    'dialog-heading',
    el('h2', { id: modal.id + 'Title' }, title),
    btn(null, t('关闭', 'Close'), 'close', () => modal.close(), 'icon'),
  );
}
function showModal(title, ...parts) {
  navOpen(false);
  const m = $('modal');
  m.replaceChildren(dialogHeader(m, title), ...parts);
  m.showModal();
}
$('modal').addEventListener('close', () => {
  if (!$('modal').open) $('modal').replaceChildren();
});
$('modal').addEventListener('cancel', (e) => {
  if (state.uploading || $('modal').ariaBusy === 'true') e.preventDefault();
});
function clearWorkspace() {
  refreshJob?.abort();
  detailsJob?.abort();
  $('drawer').close();
  $('modal').close();
  state.scope = $('query').value = $('lookupTags').value = '';
  $('ticketCode').value = $('ticketField').value = $('ticketExpected').value = '';
  $('ticketOptions').open = false;
  for (const input of $('policyFields').querySelectorAll('input')) input.value = '';
  $('policyExample').open = false;
  scopedSearch.resetQuotes();
  clearFileFilters();
  $('firstEvent').value = $('thenEvent').value = '';
  $('eventGap').value = '60';
  $('momentScore').value = '';
  $('momentScore').removeAttribute('aria-invalid');
  $('groupByDocument').checked = false;
  state.status = null;
  state.collections = [];
  state.files = [];
  clearReview();
  clearChat();
  $('stats').replaceChildren();
  $('documents').replaceChildren();
  $('types').replaceChildren();
  setMedia(null);
  resetSearch();
  navigation();
}
function accessChanged(status) {
  clearWorkspace();
  notify(t('授权已变化，请重新打开引用。', 'Access changed. Open the citation again.'));
  if (status === 401) {
    state.token = '';
    connect();
  } else refresh();
}
function connect() {
  const s = state.status;
  const photo = s?.photo_input;
  const readers = {
    default: t('默认', 'Default'),
    context: t('上下文', 'Context'),
    span: t('原文抽取', 'Span extraction'),
    quote: t('模型复核原文', 'Verified selection'),
    fact: t('短答与原文核对', 'Checked short answers'),
  };
  const token = el('input', {
    type: 'password',
    placeholder: t('未配置令牌的本地服务可留空', 'Leave blank for local access without a token'),
    autocomplete: 'off',
  });
  const form = el('form', {
    class: 'modal-body',
    onsubmit: (e) => {
      e.preventDefault();
      state.token = token.value.trim();
      clearWorkspace();
      refresh();
    },
  });
  if (s)
    form.append(
      fields([
        [t('工作空间', 'Workspace'), s.tenant],
        [t('编码器', 'Encoder'), s.encoder],
        ...(photo?.mode === 'rgb' || photo?.mode === 'jpeg'
          ? [
              [t('图片文件编码输入', 'Image file input'), photo.mode.toUpperCase()],
              [
                t('已索引图片文件', 'Indexed image files'),
                `RGB ${count(photo.rgb)} · JPEG ${count(photo.jpeg)}`,
              ],
            ]
          : []),
        [
          t('问答模式', 'Answer reader'),
          Object.hasOwn(readers, s.answer_reader) ? readers[s.answer_reader] : null,
        ],
        ...(s.sound_index
          ? [
              [
                t('声音索引', 'Sound index'),
                `CLAP · ${s.sound_index.indexed} / ${s.sound_index.total}`,
              ],
              [
                t('中文声音查询翻译', 'Chinese sound queries'),
                s.sound_index.translation ? t('本地翻译', 'Local translation') : t('关闭', 'Disabled'),
              ],
              ...(s.sound_index.pending
                ? [
                    [
                      t('待索引', 'Pending'),
                      t(
                        '请管理员运行 omnimind audio-index',
                        'Ask an administrator to run omnimind audio-index',
                      ),
                    ],
                  ]
                : []),
            ]
          : []),
        [t('版本', 'Version'), s.version],
        [t('权限', 'Access'), s.write ? t('可读写', 'Editor') : t('只读', 'Reader')],
      ]),
    );
  if (photo?.mode === 'rgb' && photo.jpeg > 0)
    form.append(
      small(
        t(
          '从同一来源重新导入后，原先使用 JPEG 的图片才会改用 RGB。原引用保留。',
          'Reimport from the same source to switch existing JPEG inputs to RGB. Earlier citations remain valid.',
        ),
      ),
    );
  form.append(
    label(t('访问令牌', 'Access token'), token),
    small(
      t(
        '只在当前页面中使用，刷新后自动清除。',
        'The token stays in this tab until you reload the page.',
      ),
    ),
    div(
      'actions',
      btn(t('取消', 'Cancel'), t('取消', 'Cancel'), null, () => $('modal').close()),
      el('button', { class: 'button primary' }, t('连接', 'Connect')),
    ),
  );
  showModal(t('连接设置', 'Connection settings'), form);
}
$('identity').onclick = connect;

let pendingCitation = null;
function receiveCitationLink() {
  if (!window.location.hash.startsWith('#cite=')) return;
  const url = window.location.href;
  pendingCitation = sourceTools.citationFromLink(url, url);
  history.replaceState(null, '', window.location.pathname + window.location.search);
  if (!pendingCitation) {
    notify(t('引用链接格式不正确。', 'Invalid citation link.'));
    return;
  }
  openPendingCitation();
}

function openPendingCitation() {
  if (!pendingCitation || restricted() || $('modal').open) return;
  const id = pendingCitation;
  pendingCitation = null;
  details({ id }, 'auto');
}
window.addEventListener('hashchange', receiveCitationLink);
$('modal').addEventListener('close', openPendingCitation);

function openCitation() {
  if ($('sidebar').classList.contains('open')) {
    navOpen(false);
    $('menu').focus();
  }
  if (restricted()) return connect();
  const error = el('p', { id: 'citationError', class: 'danger', role: 'alert' });
  const input = el('textarea', {
    id: 'citationInput',
    rows: 2,
    maxLength: 2048,
    autocomplete: 'off',
    spellcheck: false,
    autocapitalize: 'off',
    enterKeyHint: 'go',
    'aria-describedby': 'citationHint citationError',
    placeholder: t('粘贴引用、链接或编号', 'Paste a citation, link or ID'),
    oninput() {
      input.removeAttribute('aria-invalid');
      error.textContent = '';
    },
    onkeydown(e) {
      if (e.key === 'Enter' && !e.shiftKey && !e.isComposing && e.keyCode !== 229) {
        e.preventDefault();
        form.requestSubmit();
      }
    },
  });
  const hint = small(
    t(
      '按编号打开原版本，范围包括你有权查看的所有知识库。',
      'Open the cited revision in any collection you can read.',
    ),
  );
  hint.id = 'citationHint';
  const form = el(
    'form',
    {
      class: 'modal-body',
      onsubmit(e) {
        e.preventDefault();
        const id =
          sourceTools.citationId(input.value) ||
          sourceTools.citationFromLink(input.value, window.location.href);
        if (!id) {
          input.setAttribute('aria-invalid', 'true');
          error.textContent = t(
            '请粘贴一条完整引用、当前服务的引用链接或 32 位十六进制编号。',
            'Paste one citation, a link to this service or a 32-character hexadecimal ID.',
          );
          input.focus();
          return;
        }
        $('modal').close();
        details({ id }, 'auto');
      },
    },
    label(t('引用或编号', 'Citation or ID'), input),
    error,
    hint,
    div(
      'actions',
      btn(t('取消', 'Cancel'), t('取消', 'Cancel'), null, () => $('modal').close()),
      el('button', { type: 'submit', class: 'button primary' }, t('打开', 'Open')),
    ),
  );
  showModal(t('打开引用', 'Open citation'), form);
  input.focus();
}
$('openCitation').onclick = openCitation;

function emptyLibrary() {
  if (!canWrite())
    return div(
      'placeholder',
      icon('folder'),
      el('b', {}, t('暂无可浏览的文件', 'No files available')),
      small(t('请联系知识库管理员添加资料。', 'Ask your workspace administrator to add files.')),
    );
  return btn(
    null,
    t('上传文件，创建知识库', 'Upload files to start a collection'),
    null,
    () => upload(),
    'drop-zone',
  );
}
function home() {
  resetSearch();
  const files = inScope();
  if (!files.length) {
    const panel = emptyLibrary();
    if (canWrite()) {
      panel.append(
        div('cloud', icon('upload')),
        div(
          'drop-copy',
          el('b', {}, t('上传第一份资料', 'Add your first file')),
          small(t('拖放文件到此处，或点击选择文件', 'Drop files here or click to browse')),
        ),
        div(
          'formats',
          ...['text', 'pdf', 'image', 'audio', 'video'].map((modality) => badge({ modality })),
        ),
      );
      droppable(panel, (files) => upload(files));
    }
    $('output').replaceChildren(panel);
    return;
  }
  const recent = files.sort((a, b) => new Date(b.created_at) - new Date(a.created_at)).slice(0, 5);
  $('output').replaceChildren(
    div(
      'list-heading',
      el('h2', {}, t('最近添加', 'Recently added')),
      btn(
        t('全部文件', 'All files'),
        t('查看全部文件', 'View all files'),
        'arrow',
        () => changeView('library'),
        'button quiet reverse',
      ),
    ),
    div('recent', ...recent.map((doc) => fileRow(doc, false))),
  );
}
function fileRow(doc, full) {
  const info = div(
    'file-info',
    el('b', { class: 'truncate' }, doc.title),
    small([doc.collection, ...(doc.tags || []).map((t) => '#' + t)].join('  ·  ')),
  );
  const button = btn(null, doc.title, null, () => details(doc, false), 'file-main');
  const when = localDate(doc.created_at);
  button.append(badge(doc), info);
  if (full) button.append(div('file-count', segmentCount(doc.segments)));
  button.append(div('file-size', size(doc.size)), div('file-date', when), icon('right'));
  return div(
    'file-row',
    button,
    full && canWrite()
      ? btn(null, t('删除 ', 'Delete ') + doc.title, 'remove', () => remove(doc), 'icon danger')
      : null,
  );
}
function clearFileFilters() {
  state.fileTags = [];
  state.fileType = $('filter').value = '';
  $('fileTag').replaceChildren();
  $('appliedTags').replaceChildren();
  $('fileMatches').textContent = '';
  $('fileFilters').hidden = $('fileTag').hidden = true;
}
function renderTags(docs) {
  const known = new Set(docs.flatMap((file) => file.tags || []));
  state.fileTags = state.fileTags.filter((tag) => known.has(tag));
  const selector = $('fileTag');
  selector.hidden = !known.size;
  selector.replaceChildren(
    el(
      'option',
      { value: '' },
      state.fileTags.length ? t('添加标签', 'Add tag') : t('全部标签', 'All tags'),
    ),
  );
  const order = new Intl.Collator(locale, { numeric: true });
  const options = document.createDocumentFragment();
  for (const tag of [...known].sort(order.compare))
    options.append(el('option', { value: tag, disabled: state.fileTags.includes(tag) }, tag));
  selector.append(options);
  $('appliedTags').replaceChildren(
    ...state.fileTags.map((tag) =>
      btn(
        tag,
        t('移除筛选标签 ', 'Remove tag ') + tag,
        'close',
        () => {
          state.fileTags = state.fileTags.filter((t) => t !== tag);
          renderTags(docs);
          listFiles();
          selector.focus();
        },
        'filter-chip',
      ),
    ),
  );
}
$('fileTag').onchange = (event) => {
  const tag = event.target.value;
  if (!tag || state.fileTags.includes(tag)) return;
  state.fileTags.push(tag);
  renderTags(inScope());
  listFiles();
};
$('clearFilters').onclick = () => {
  clearFileFilters();
  renderFiles();
  $('filter').focus();
};
function renderFiles() {
  const docs = inScope();
  renderTags(docs);
  $('stats').textContent =
    fileCount(docs.length) +
    ' · ' +
    segmentCount(docs.reduce((n, f) => n + f.segments, 0)) +
    ' · ' +
    size(docs.reduce((n, f) => n + f.size, 0));
  $('types').replaceChildren(
    el(
      'select',
      {
        'aria-label': t('文件类型', 'File type'),
        onchange: (e) => {
          state.fileType = e.target.value;
          listFiles();
        },
      },
      ...Object.entries({ '': t('全部类型', 'All types'), ...names }).map(([v, label]) =>
        el('option', { value: v, selected: state.fileType === v }, label),
      ),
    ),
  );
  listFiles();
}
function selectedFiles(files, type, tags, filter) {
  return files
    .filter(
      (f) =>
        (!type || type === f.modality) &&
        tags.every((tag) => f.tags?.includes(tag)) &&
        (!filter ||
          [f.title, f.source, ...(f.tags || [])].some((s) => s?.toLowerCase().includes(filter))),
    )
    .sort((a, b) => new Date(b.created_at) - new Date(a.created_at));
}
function listFiles(limit = 50) {
  const filter = $('filter').value.toLowerCase().trim();
  const docs = selectedFiles(inScope(), state.fileType, state.fileTags, filter);
  $('fileFilters').hidden = !(filter || state.fileType || state.fileTags.length);
  $('fileMatches').textContent = t('符合条件的文件 ', 'Matching files ') + count(docs.length);
  const list = $('documents');
  if (!docs.length) {
    const empty = div(
      'placeholder',
      icon('folder'),
      el(
        'b',
        {},
        inScope().length
          ? t('没有匹配的文件', 'No matching files')
          : t('知识库中还没有文件', 'This collection is empty'),
      ),
    );
    if (!inScope().length && canWrite())
      empty.append(
        btn(
          t('上传文件', 'Upload'),
          t('上传文件', 'Upload'),
          'upload',
          () => upload(),
          'button outline',
        ),
      );
    list.replaceChildren(empty);
    return;
  }
  list.replaceChildren(...docs.slice(0, limit).map((doc) => fileRow(doc, true)));
  if (docs.length > limit)
    list.append(
      btn(
        t('加载更多', 'Show more'),
        t('加载更多', 'Show more'),
        'down',
        () => listFiles(limit + 50),
        'button outline more',
      ),
    );
}
$('filter').oninput = () => listFiles();
function remove(doc) {
  const finish = (message) => {
    if (confirm.isConnected) $('modal').close();
    notify(message);
    return refresh();
  };
  const confirm = el(
    'button',
    {
      class: 'button destructive',
      onclick: async () => {
        confirm.disabled = true;
        try {
          await api('/api/documents/' + enc(doc.id) + '?if_current=true', { method: 'DELETE' });
        } catch (err) {
          if (err.status === 409)
            return finish(
              t(
                '文件已变更，未删除。请核对最新版本后重新确认。',
                'File changed. Nothing was deleted. Check the latest version and confirm again.',
              ),
            );
          confirm.disabled = false;
          warning.textContent = errorText(err);
          return;
        }
        if (
          chat.sources.some(
            (hit) =>
              hit.document_id === doc.id ||
              (hit.collection === doc.collection && hit.source === doc.source),
          )
        )
          invalidateChatScope();
        return finish(t('文件已删除', 'File deleted'));
      },
    },
    t('确认删除', 'Delete all versions'),
  );
  const warning = div('danger', '');
  showModal(
    t('删除文件', 'Delete file'),
    div(
      'modal-body',
      el(
        'p',
        {},
        t(
          `将从「${doc.collection}」删除「${doc.title}」的当前版本 v${doc.version} 及同一来源的全部历史版本，是否继续？`,
          `Delete the current version (v${doc.version}) of “${doc.title}” in “${doc.collection}” and all previous versions of the same source?`,
        ),
      ),
      doc.source !== doc.title ? small(t('来源 ', 'Source ') + doc.source) : null,
      /^folder\/[a-f0-9]{32}\//.test(doc.source)
        ? el(
            'p',
            {},
            t(
              '如果这个文件来自文件夹同步，请先暂停同步。原文件仍在时，下次同步会重新导入。要保留历史和旧引用，请将原文件移出同步目录，再用 --retire-missing 撤下。',
              'If this file is synced, pause the watcher first. The next sync will reimport a file that remains in the folder. To keep history and citations, move the file out of the folder and run sync-folder with --retire-missing instead.',
            ),
          )
        : null,
      warning,
      div(
        'actions',
        btn(t('取消', 'Cancel'), t('取消', 'Cancel'), null, () => $('modal').close()),
        confirm,
      ),
    ),
  );
}

function droppable(node, drop) {
  node.addEventListener('dragover', (e) => {
    e.preventDefault();
    if (e.dataTransfer.types.includes('Files')) node.classList.add('dragging');
  });
  node.addEventListener('dragleave', (e) => {
    if (!node.contains(e.relatedTarget)) node.classList.remove('dragging');
  });
  node.addEventListener('drop', (e) => {
    e.preventDefault();
    node.classList.remove('dragging');
    if (e.dataTransfer.files.length) drop([...e.dataTransfer.files]);
  });
}
function uploadData(file, collection, tags, clearTags, first) {
  const data = new FormData();
  data.set('file', file);
  data.set('collection', collection);
  data.set('keep_title', 'true');
  if (first) data.set('if_collection_empty', 'true');
  const labels = tags
    .split(/[,，、]/)
    .map((tag) => tag.trim())
    .filter(Boolean);
  if (clearTags || labels.length) data.set('tags', clearTags ? '' : labels.join(','));
  else data.set('keep_tags', 'true');
  return data;
}

function upload(initial = [], create = false) {
  if (!canWrite()) return;
  const allowed = create ? newCollections() : allowedCollections();
  if (allowed?.length === 0) return;
  const taken = new Set();
  let created = '';
  const duplicate = t(
    '此知识库已存在，请换一个名称。要更新已有资料，请使用「上传文件」。',
    'Collection already exists. Choose another name or use Upload to update existing files.',
  );
  let files = [...initial];
  const picker = el('input', { type: 'file', multiple: true, hidden: true });
  const zone = btn(
    null,
    t('选择上传文件', 'Select files to upload'),
    null,
    () => picker.click(),
    'file-picker',
  );
  zone.append(
    icon('upload'),
    el('b', {}, t('点击选择或将文件拖到这里', 'Click to browse or drag files here')),
    small(
      t(
        '支持文档、图片、音频、视频，可批量上传',
        'Select one or more documents, images, audio or video files',
      ),
    ),
  );
  // A named grant can exist before its first file appears in /api/collections.
  let collection;
  let names = null;
  if (allowed) {
    const selected = allowed.includes(state.scope)
      ? state.scope
      : allowed.length === 1
        ? allowed[0]
        : '';
    collection = el(
      'select',
      { id: 'uploadCollection', required: true },
      el(
        'option',
        { value: '', disabled: true },
        t('请选择已授权的知识库', 'Select an authorized collection'),
      ),
      ...allowed.map((name) => el('option', { value: name }, name)),
    );
    collection.value = selected;
  } else {
    collection = el('input', {
      id: 'uploadCollection',
      required: true,
      autocomplete: 'off',
      placeholder: create
        ? t('输入新知识库名称', 'Enter a new collection name')
        : t('输入新名称或选择已有知识库', 'Choose a collection or enter a new name'),
      maxLength: 80,
      value: create
        ? ''
        : state.scope ||
          (state.collections.length > 1
            ? ''
            : state.collections[0]?.name || t('默认知识库', 'My collection')),
    });
    if (!create) {
      names = el(
        'datalist',
        { id: 'destinations' },
        ...state.collections.map((c) => el('option', { value: c.name })),
      );
      collection.setAttribute('list', 'destinations');
    }
  }
  const tags = el('input', {
    id: 'uploadTags',
    maxLength: 4096,
    placeholder: t('如 产品、手册（以逗号分隔）', 'Enter tags separated by commas'),
  });
  const clearTags = el('input', { id: 'clearUploadTags', type: 'checkbox', autocomplete: 'off' });
  clearTags.onchange = () => {
    tags.disabled = clearTags.checked;
  };
  const warning = el('div', { id: 'uploadWarning', class: 'danger', role: 'alert' });
  const report = div('upload-report');
  const repeated = el(
    'span',
    { id: 'uploadRepeated', class: 'danger', role: 'status' },
    t(
      '队列中有同名文件。它们将依次更新同一来源，只有最后成功的一份会出现在当前检索中。',
      'Files with the same name update one source in order. Searches will show the last successful upload.',
    ),
  );
  const submit = el(
    'button',
    { type: 'submit', class: 'button primary' },
    t('上传并索引', 'Upload and index'),
  );
  const cancel = btn(t('取消', 'Cancel'), t('取消', 'Cancel'), null, () => $('modal').close());
  function draw() {
    const labels = files.map((file) => file.name.split(/[\\/]/).pop().trim());
    repeated.hidden = new Set(labels).size === labels.length;
    report.replaceChildren(
      ...files.map((f, i) =>
        div(
          'queue-item',
          el('span', { class: 'truncate' }, f.name),
          small(size(f.size)),
          btn(
            null,
            t('移除 ', 'Remove ') + f.name,
            'close',
            () => {
              files.splice(i, 1);
              draw();
            },
            'icon',
          ),
        ),
      ),
    );
    submit.disabled = !files.length || (allowed !== null && !allowed.includes(collection.value));
  }
  if (allowed) collection.onchange = draw;
  function add(next) {
    if (state.uploading) return;
    files.push(...next);
    draw();
  }
  droppable(zone, add);
  picker.onchange = () => {
    add([...picker.files]);
    picker.value = '';
  };
  const form = el(
    'form',
    { class: 'modal-body upload-form' },
    label(t('知识库', 'Collection'), collection),
    names,
    allowed && allowed.length > 1
      ? small(
          t(
            '仅列出已授权的知识库，请确认上传位置。',
            'Only authorized collections are shown. Confirm your destination.',
          ),
        )
      : null,
    create
      ? small(
          t(
            '添加首份资料时，将自动创建该知识库。',
            'Uploading the first file creates the collection.',
          ),
        )
      : small(
          t(
            '同一库内的同名资料按版本保存，请确认导入位置。',
            'Files with the same name in one collection are saved as versions.',
          ),
        ),
    zone,
    picker,
    report,
    repeated,
    div(
      'upload-tags',
      label(t('标签（可选）', 'Tags (optional)'), tags),
      create
        ? null
        : small(
            t(
              '保留原有标题。留空沿用各文件的标签，填写则统一替换。',
              'Titles stay the same. Leave tags blank to keep each file’s tags, or enter replacements.',
            ),
          ),
      create
        ? null
        : el('label', { class: 'clear-tags' }, clearTags, t('清空已有标签', 'Clear existing tags')),
    ),
    warning,
    div('actions', cancel, submit),
  );
  form.onsubmit = async (e) => {
    e.preventDefault();
    if (state.uploading || !files.length) return;
    const target = collection.value.trim();
    if (allowed && !allowed.includes(target)) {
      warning.textContent = t('请选择已授权的知识库。', 'Choose an authorized collection.');
      return;
    }
    if (
      create &&
      target !== created &&
      (taken.has(target) || state.collections.some((c) => c.name === target))
    ) {
      warning.textContent = duplicate;
      collection.focus();
      return;
    }
    if (!target || /[\\/\n\r]/.test(target)) {
      warning.textContent = t(
        '请输入不含路径分隔符的知识库名称。',
        'Enter a collection name without slashes or backslashes.',
      );
      return;
    }
    const controls = $('modal').querySelectorAll('input,button,select');
    controls.forEach((x) => (x.disabled = true));
    state.uploading = true;
    warning.textContent = '';
    const failed = [];
    let conflict = false;
    const rows = [...report.children];
    for (const [i, file] of files.entries()) {
      submit.textContent = t('索引中 ', 'Indexing ') + (i + 1) + ' / ' + files.length;
      // Keep the guard until the first success, including after a failed file or a rename.
      const first = create && target !== created;
      const body = uploadData(file, target, tags.value, clearTags.checked, first);
      try {
        await api('/api/documents', { method: 'POST', body });
        if (first) created = target;
        rows[i].replaceChildren(el('span', { class: 'truncate' }, file.name), icon('check'));
      } catch (err) {
        if (err.status === 409) {
          conflict = true;
          if (first) {
            taken.add(target);
            break;
          }
        }
        const reason =
          err.status === 409
            ? t(
                '资料已变更，请核对最新版本后重试。',
                'File changed. Check the latest version and retry.',
              )
            : errorText(err);
        failed.push([file, reason]);
      }
    }
    const collision = taken.has(target);
    const n = collision ? 0 : files.length - failed.length;
    const keepScope = hasChat() && state.scope !== target;
    if (n) {
      if (!keepScope) state.scope = target;
      clearFileFilters();
    }
    if (n || conflict) await refresh();
    state.uploading = false;
    if (n && !failed.length) {
      $('modal').close();
      notify(
        keepScope
          ? t(
              `已上传到「${target}」，对话范围未变。`,
              `Uploaded to “${target}”. Chat scope unchanged.`,
            )
          : t('已索引 ' + n + ' 份资料', 'Indexed ' + fileCount(n)),
      );
      return;
    }
    controls.forEach((x) => (x.disabled = false));
    tags.disabled = clearTags.checked;
    if (create && allowed) {
      // Retain the collection this batch just created for retries, but no other occupied names.
      const existing = new Set(state.collections.map((c) => c.name));
      for (const option of [...collection.options]) {
        const name = option.value;
        if (name !== created && (taken.has(name) || existing.has(name))) option.remove();
      }
      if (collision) collection.value = '';
    }
    if (collision) {
      // None succeeded. Keep the whole queue and require an explicit new destination.
      draw();
      warning.textContent =
        allowed && collection.options.length === 1
          ? t(
              '已授权的知识库都已存在。请取消后选择「上传文件」。',
              'All authorized collections already exist. Cancel and choose Upload.',
            )
          : duplicate;
      submit.textContent = t('上传并索引', 'Upload and index');
      collection.focus();
      return;
    }
    files = failed.map(([file]) => file);
    draw();
    warning.textContent = failed.map(([file, reason]) => file.name + ' · ' + reason).join('\n');
    submit.textContent = t('重试未成功的文件', 'Retry failed uploads');
  };
  draw();
  showModal(create ? t('新建知识库', 'New collection') : t('上传文件', 'Upload'), form);
  if (create) collection.focus();
}
$('import').onclick = () => upload();
$('newShelf').onclick = () => upload([], true);

// Search jobs own their object URLs. Replacing a search also cancels in-flight previews.
function job() {
  const controller = new AbortController();
  const urls = [];
  controller.signal.addEventListener('abort', () => urls.forEach((url) => URL.revokeObjectURL(url)));
  controller.url = (blob) => {
    if (controller.signal.aborted) throw new DOMException('Cancelled', 'AbortError');
    const url = URL.createObjectURL(blob);
    urls.push(url);
    return url;
  };
  return controller;
}
function resetSearch() {
  lastResults = null;
  delete $('tourBack').dataset.example;
  if (!$('pageNotice').hidden) updatePageNotice();
  searchJob?.abort();
  $('output').replaceChildren();
  $('searchView').classList.remove('active');
  $('submit').disabled = false;
}
const isSequence = () => state.action === 'find' && $('mode').value === 'sequence';
const isMoments = () => state.action === 'find' && $('mode').value === 'moments';
const isAttachments = () => state.action === 'find' && $('mode').value === 'attachments';
const isPages = () => state.action === 'find' && $('mode').value === 'pages';
const isLookup = () => state.action === 'find' && $('mode').value === 'lookup';
const isQuotes = () => state.action === 'find' && $('mode').value === 'quotes';
const isTicket = () => state.action === 'find' && $('mode').value === 'ticket';
const isPolicy = () => state.action === 'find' && $('mode').value === 'policy';
const taggedMode = () => isLookup() || isQuotes() || isTicket();
const scopedMode = () => taggedMode() || isPolicy();
const scopedResults = () =>
  lastResults?.lookup || lastResults?.quotes || lastResults?.ticket || lastResults?.policy;

function updatePageNotice() {
  const scores = lastResults?.pages ? lastResults.result[0]?.scores : null;
  const { page_views_indexed: indexed, page_count: total } = scores || {};
  const note = $('pageNotice');
  if (
    !Number.isSafeInteger(total) ||
    total < 1 ||
    !Number.isSafeInteger(indexed) ||
    indexed < 0 ||
    indexed > total
  ) {
    note.textContent = t(
      '每页只显示一条结果。点击结果可查看 PDF 原页。',
      'Open any result to view the original PDF page. Each page appears only once.',
    );
    return;
  }
  const coverage = count(indexed) + ' / ' + count(total);
  note.textContent =
    indexed === total
      ? t(
          '按段落、整页词频和图文向量检索。图文索引已覆盖 ' + coverage + ' 页。',
          'Searching passages, page keywords and visual embeddings (' + coverage + ' pages indexed).',
        )
      : t(
          '按段落和整页词频检索。图文索引覆盖 ' + coverage + ' 页，全部覆盖后启用。',
          'Searching passages and page keywords. Visual matching starts at full coverage (' +
            coverage +
            ' pages indexed).',
        );
}

function updateTicketSummary() {
  const values = [
    ['ticketCode', t('编号', 'Code')],
    ['ticketField', t('字段', 'Field')],
    ['ticketExpected', t('预期值', 'Expected')],
  ]
    .map(([id, label]) => ($(id).value.trim() ? label + ' ' + $(id).value.trim() : ''))
    .filter(Boolean);
  $('ticketOverrides').textContent = values.length ? ' · ' + values.join(' · ') : '';
}
function focusQuery() {
  $(isSequence() ? 'firstEvent' : isPolicy() ? 'policyCode' : 'query').focus();
}
// Review is opt-in. Only an explicit submission can send raw evidence to the selected model.
function setMedia(file, related = null) {
  if (file && state.action === 'ask') state.action = 'find';
  state.related = related;
  state.media = file;
  const reviewing = state.action === 'perceive';
  const attached = !!(file || related);
  for (const action of ['find', 'ask', 'perceive']) {
    $(action).setAttribute('aria-pressed', state.action === action);
  }
  $('attachment').hidden = !attached;
  $('attachment').replaceChildren();
  if (attached) {
    const prefix = reviewing
      ? t('仅此片段 · ', 'Only this segment · ')
      : t('相似片段 · ', 'Similar to ');
    const name = file ? file.name : prefix + related.title + ' ' + where(related);
    $('attachment').append(
      icon('attach'),
      el('span', { class: 'truncate', title: name }, name),
      btn(null, t('移除附件', 'Remove attachment'), 'close', () => setMedia(null), 'icon'),
    );
  }
  $('media').value = '';
  $('modeControl').hidden = state.action !== 'find';
  for (const mode of [
    'lexical',
    'lookup',
    'quotes',
    'ticket',
    'policy',
    'pages',
    'attachments',
    'sequence',
    'moments',
  ])
    $(mode).disabled = attached;
  if (attached && $('mode').selectedOptions[0].disabled) $('mode').value = 'hybrid';
  const sequence = isSequence();
  const policy = isPolicy();
  const moments = isMoments();
  const withAttachments = isAttachments();
  const pages = isPages();
  const lookup = isLookup();
  const textOnly = sequence || moments || withAttachments || pages || scopedMode();
  $('groupControl').hidden = textOnly || state.action !== 'find';
  updateGroupHint();
  $('lookupControl').hidden = $('lookupTags').disabled = !taggedMode();
  $('policyFields').hidden = $('policyFields').disabled = !policy;
  scopedSearch.quoteControls(isQuotes());
  $('ticketControls').hidden = $('ticketFields').disabled = !isTicket();
  updateTicketSummary();
  $('modeShortcuts').hidden = attached || state.action !== 'find';
  for (const button of $('modeShortcuts').children) {
    button.setAttribute('aria-pressed', button.dataset.mode === $('mode').value ? 'true' : 'false');
  }
  $('events').disabled = $('events').hidden = !sequence;
  $('query').hidden = sequence || policy;
  $('search').noValidate = sequence || moments || policy;
  $('attach').hidden = textOnly || state.action === 'ask' || (reviewing && !!related);
  $('mediaNotice').hidden = !reviewing;
  $('attachmentNotice').hidden = !withAttachments;
  $('attachmentBudget').hidden = inTour();
  $('pageNotice').hidden = !pages;
  $('momentScore').disabled = $('momentNotice').hidden = !moments;
  if (lookup) {
    $('query').setAttribute('aria-describedby', 'lookupHint');
    $('query').placeholder = t('输入故障码或 SKU，例如 E17…', 'Enter an error code or SKU, e.g. E17…');
  } else if (isQuotes()) {
    $('query').setAttribute('aria-describedby', 'quoteHint');
  } else if (isTicket()) {
    $('query').setAttribute('aria-describedby', 'ticketHint');
    $('query').placeholder = t(
      '例如，Model-X v2 出现 E17，该怎么处理？',
      'How do I fix E17 on Model-X v2?',
    );
  } else if (pages) {
    updatePageNotice();
    $('query').setAttribute('aria-describedby', 'pageNotice');
    $('query').placeholder = t(
      '输入关键词或描述，查找对应的 PDF 页面…',
      'Type keywords or describe a PDF page…',
    );
  } else if (withAttachments) {
    $('query').setAttribute('aria-describedby', 'attachmentNotice');
    $('query').placeholder = t(
      '输入关键词，查找文档和已关联的图片、音频或视频…',
      'Search for documents and linked images, audio or video…',
    );
  } else if (moments) {
    $('query').setAttribute('aria-describedby', 'momentAdvice');
    $('query').placeholder = t(
      '描述一个场景或连续事件，例如「先看到闪电，然后听到雷声」…',
      'Describe a moment, e.g. a flash of lightning, then thunder…',
    );
  } else if (reviewing) {
    $('query').setAttribute('aria-describedby', 'mediaNotice');
    $('query').placeholder = related
      ? t('这段资料中有哪些细节？', 'Ask about this segment…')
      : file
        ? t('将用附件匹配库内资料，请输入问题…', 'Ask about library media matching the attached file…')
        : t(
            '提问以回看库中的图片、文档页或音视频…',
            'Ask about images, document pages, audio or video in your library…',
          );
  } else {
    $('query').removeAttribute('aria-describedby');
    $('query').placeholder =
      state.action === 'ask'
        ? t('向知识库提问，查看有据可查的回答…', 'Ask a question to get an answer with sources…')
        : attached
          ? t('可添加文字，补充想要查找的内容…', 'Add text to narrow your search…')
          : t(
              '输入关键词，或拖入一张图片、一段音频或视频…',
              'Type keywords or drop an image, audio clip or video…',
            );
  }
}
for (const action of ['find', 'ask', 'perceive']) {
  $(action).onclick = () => {
    if (action === 'perceive' && !canReview()) return;
    if (state.action !== action) {
      state.action = action;
      setMedia(action === 'ask' ? null : state.media);
      if (!restricted()) home();
    }
    focusQuery();
  };
}
$('mode').onchange = () => {
  const wasSequence = !$('events').hidden;
  const wasMoments = !$('momentNotice').hidden;
  const hadAttachments = !$('attachmentNotice').hidden;
  const wasPages = !$('pageNotice').hidden;
  const hadScope = !$('lookupControl').hidden;
  const wasTicket = !$('ticketControls').hidden;
  const wasQuotes = !$('quoteOptions').hidden;
  const wasPolicy = !$('policyFields').hidden;
  setMedia(state.media, state.related);
  if (
    isSequence() !== wasSequence ||
    isMoments() !== wasMoments ||
    isAttachments() !== hadAttachments ||
    isPages() !== wasPages ||
    taggedMode() !== hadScope ||
    wasPolicy !== isPolicy() ||
    wasTicket !== isTicket() ||
    wasQuotes !== isQuotes()
  ) {
    if (!restricted()) home();
    focusQuery();
  }
};
for (const button of $('modeShortcuts').children) {
  button.onclick = () => {
    if (state.action !== 'find' || state.media || state.related) return;
    const mode = button.dataset.mode;
    $('mode').value = $('mode').value === mode ? 'hybrid' : mode;
    $('mode').onchange();
  };
}
function changeGrouping() {
  if ($('searchView').classList.contains('active')) return submit(lastResults?.filter);
}
$('groupByDocument').onchange = changeGrouping;
$('query').addEventListener('input', updateGroupHint);
$('momentScore').oninput = (e) => e.target.removeAttribute('aria-invalid');
$('swapEvents').onclick = () => {
  const first = $('firstEvent');
  const then = $('thenEvent');
  [first.value, then.value] = [then.value, first.value];
  if ($('searchView').classList.contains('active')) submit();
  else focusQuery();
};
$('attach').onclick = () => $('media').click();
$('media').onchange = () => setMedia($('media').files[0] || null);
droppable($('search'), (files) => {
  if (scopedMode()) {
    notify(t('此检索方式仅接受文字。', 'Use text for this search method.'));
    focusQuery();
    return;
  }
  if (isPages()) {
    notify(t('PDF 页面检索只接受文字。', 'Enter text to search PDF pages.'));
    focusQuery();
    return;
  }
  if (isAttachments()) {
    notify(t('文档与附件检索只接受文字。', 'Docs & media accepts text queries only.'));
    focusQuery();
    return;
  }
  if (isMoments()) {
    notify(t('音视频时段检索只接受文字描述。', 'Moments accepts text descriptions only.'));
    focusQuery();
    return;
  }
  if (isSequence() && !restricted()) home();
  setMedia(files[0]);
  $('query').focus();
});
for (const input of [
  $('query'),
  $('lookupTags'),
  $('quoteChannel'),
  $('quoteMatch'),
  $('quoteVoice'),
  $('ticketCode'),
  $('ticketField'),
  $('ticketExpected'),
  ...$('policyFields').querySelectorAll('input'),
]) {
  input.addEventListener('input', () => {
    if (isTicket()) updateTicketSummary();
    if (isQuotes() && (input === $('quoteChannel') || input === $('quoteMatch')))
      scopedSearch.quoteControls(true);
    if (scopedMode() && $('searchView').classList.contains('active')) home();
  });
}
$('query').onkeydown = (e) => {
  if (e.key === 'Enter' && !e.shiftKey && !e.isComposing && e.keyCode !== 229) {
    e.preventDefault();
    submit();
  }
};
$('search').onsubmit = (e) => {
  e.preventDefault();
  submit();
};
function sequenceQuery() {
  const first = $('firstEvent').value.trim();
  const then = $('thenEvent').value.trim();
  const gap = $('eventGap');
  if (!first || !then || first.toLowerCase() === then.toLowerCase()) {
    notify(t('请分别描述两个不同的事件。', 'Describe two different events.'));
    $(first ? 'thenEvent' : 'firstEvent').focus();
    return null;
  }
  if (!gap.validity.valid) {
    notify(t('最大间隔应在 0 至 21600 秒之间。', 'Enter a gap between 0 and 21,600 seconds.'));
    gap.focus();
    return null;
  }
  return { first, then, max_gap: gap.valueAsNumber, limit: 20, ...collArg() };
}
function lookupQuery(code) {
  if (code.length < 2 || code.length > 64 || !/^[A-Za-z0-9]+(?:[._/-][A-Za-z0-9]+)*$/.test(code)) {
    notify(
      t(
        '请输入 2 至 64 位英文或数字编号，中间可用 - _ . / 分隔。',
        'Enter 2–64 letters or digits. You can separate them with - _ . /.',
      ),
    );
    $('query').focus();
    return null;
  }
  const filters = scopedFilters();
  return filters ? { code, ...filters, limit: 10 } : null;
}
function scopedFilters() {
  const raw = $('lookupTags').value.trim();
  const tags = raw ? raw.split(/[,，、]/).map((s) => s.trim()) : [];
  if (
    tags.length > 8 ||
    new Set(tags).size !== tags.length ||
    tags.some((tag) => !tag || Array.from(tag).length > 80)
  ) {
    notify(
      t(
        '请输入至多 8 个不同的标签，每个 1 至 80 字。',
        'Use up to 8 distinct tags of 1–80 characters each.',
      ),
    );
    $('lookupTags').focus();
    return null;
  }
  return { ...collArg(), ...(tags.length ? { required_tags: tags } : {}) };
}
async function submit(filter = '', example = '') {
  const query = $('query').value.trim();
  const { action, media, related } = state;
  const reviewing = action === 'perceive';
  const ask = action !== 'find';
  if (reviewing && !canReview()) return;
  if (reviewing && !query) {
    notify(t('请先输入要核实的问题。', 'Enter a question to review the evidence.'));
    $('query').focus();
    return;
  }
  if (restricted()) {
    connect();
    return;
  }
  const sequence = isSequence() ? sequenceQuery() : null;
  const lookup = isLookup() ? lookupQuery(query) : null;
  const quotes = isQuotes() ? scopedSearch.quoteRequest(query, scopedFilters()) : null;
  const ticket = isTicket() ? scopedSearch.ticketRequest(query, scopedFilters()) : null;
  const policy = isPolicy() ? scopedSearch.policyRequest(collArg()) : null;
  if (scopedMode() && !lookup && !quotes && !ticket && !policy) {
    home();
    return;
  }
  const moments = isMoments();
  const withAttachments = isAttachments();
  const pages = isPages();
  const score = $('momentScore');
  const threshold = moments && !score.disabled && score.value !== '' ? score.valueAsNumber : null;
  if (
    moments &&
    !score.disabled &&
    (!score.validity.valid || (threshold !== null && !Number.isFinite(threshold)))
  ) {
    home();
    score.setAttribute('aria-invalid', 'true');
    notify(
      t(
        '整句最低相似度请填 0 至 1 之间的数字，或留空。',
        'Enter a number from 0 to 1 for minimum query similarity, or leave it blank.',
      ),
    );
    score.focus();
    return;
  }
  if (isSequence() && !sequence) {
    home();
    return;
  }
  if (!sequence && !policy && !query && !media && !related) {
    home();
    $('query').focus();
    return;
  }
  const run = () => submit(filter, example);
  resetSearch();
  if (example) $('tourBack').dataset.example = example;
  const task = (searchJob = job());
  $('searchView').classList.add('active');
  window.scrollTo(0, 0);
  const output = $('output');
  $('submit').disabled = true;
  const args = {
    query,
    ...collArg(),
    limit: reviewing ? (related ? 1 : 4) : ask ? 6 : moments || withAttachments ? 5 : 20,
  };
  const grouped =
    !ask &&
    !sequence &&
    !moments &&
    !withAttachments &&
    !pages &&
    !scopedMode() &&
    $('groupByDocument').checked;
  if (grouped) args.group_by = 'document';
  if (threshold !== null) args.min_query_score = threshold;
  output.replaceChildren(
    div(
      'placeholder',
      div('spin', icon('spin')),
      small(
        reviewing
          ? t('模型正在查看原始证据…', 'Reviewing original media…')
          : ask
            ? t('正在核对证据…', 'Checking sources…')
            : t('正在检索…', 'Searching…'),
      ),
    ),
  );
  try {
    let result;
    const req = { method: 'POST', signal: task.signal };
    if (lookup) result = await api('/api/lookup', { ...req, json: lookup });
    else if (quotes) result = await api('/api/search/quotes', { ...req, json: quotes });
    else if (ticket) result = await api('/api/ticket', { ...req, json: ticket });
    else if (policy) result = await api('/api/policy', { ...req, json: policy });
    else if (sequence) result = await api('/api/search/sequence', { ...req, json: sequence });
    else if (moments) result = await api('/api/search/moments', { ...req, json: args });
    else if (pages) result = await api('/api/search/pages', { ...req, json: { query, ...collArg() } });
    else if (withAttachments)
      result = await api('/api/search/attachments', {
        ...req,
        json:
          example === 'attachments' && inTour()
            ? { ...args, limit: 1, attachment_limit: 3 }
            : { ...args, attachment_limit: 5 },
      });
    else if (action === 'ask') result = await api('/api/answer', { ...req, json: args });
    else if (media) {
      const fd = new FormData();
      for (const [k, v] of Object.entries(args)) fd.set(k, v);
      fd.set('file', media);
      if (!reviewing) {
        if (filter) fd.set('modalities', filter);
        fd.set('mode', $('mode').value);
      }
      result = await api(reviewing ? '/api/perceive/media' : '/api/search/media', {
        ...req,
        body: fd,
      });
    } else {
      if (!reviewing) {
        if (filter) args.modalities = [filter];
        args.mode = $('mode').value;
      }
      if (related) args.evidence_id = related.id;
      result = await api(reviewing ? '/api/perceive' : '/api/search', { ...req, json: args });
    }
    if (task.signal.aborted) return;
    lastResults = {
      result,
      ask,
      lookup,
      quotes,
      ticket,
      policy,
      check: lookup ? { selected: new Set(), field: '', expected: '', question: '' } : null,
      filter,
      reviewing,
      sequence,
      moments,
      withAttachments,
      pages,
      grouped,
      // Only a plain text search has a mode in its JSON body and no source seed.
      textSearch: args.mode && !related ? args : null,
      threshold,
    };
    renderResults(lastResults, task);
  } catch (err) {
    if (task.signal.aborted) return;
    let message;
    if (quotes?.voice && err.status === 422)
      message = t(
        '服务未接受这次查询。请核对字幕标注，或确认服务支持说话人筛选。',
        'Query rejected. Check the WebVTT label and support for speaker filtering.',
      );
    else if (quotes?.match === 'han' && err.status === 422)
      message = t(
        '服务未接受简繁查询。请改用「原文匹配」，或确认服务支持简繁通查。',
        'The service rejected this query. Use Literal or check support for Chinese variants.',
      );
    output.replaceChildren(
      div(
        'placeholder',
        small(message || errorText(err)),
        btn(t('重试', 'Try again'), t('重试', 'Try again'), 'retry', run),
      ),
    );
  } finally {
    if (!task.signal.aborted) $('submit').disabled = false;
  }
}

function thumbnail(hit, previews) {
  const img = el('img', { class: 'thumb', alt: '' });
  img.dataset.id = hit.id;
  previews.observe(img);
  return img;
}

function eventButton(hit, previews, order, prompt, play = false) {
  const title = [order, play ? null : prompt, hit.title, where(hit)].filter(Boolean).join(' · ');
  const button = btn(null, title, null, () => details(hit, true, [], play), 'event-link');
  button.append(hit.modality === 'video' ? thumbnail(hit, previews) : badge(hit));
  button.append(
    div(
      'result-body',
      div('row-heading', small(order), prompt ? el('b', { class: 'truncate' }, prompt) : null),
      el('span', { class: 'where' }, where(hit)),
    ),
    icon(play ? 'play' : 'right'),
  );
  return selectable(hit, button, 'pick-event');
}
function eventHeading(first, range) {
  return div(
    'row-heading',
    badge(first),
    el('b', { class: 'truncate', title: first.title }, first.title),
    el('span', { class: 'muted truncate' }, first.collection),
    range ? el('span', { class: 'where' }, where(range)) : null,
  );
}
function sequenceResult({ first, then, gap }, query, previews) {
  const seconds = gap.toLocaleString(locale, { maximumFractionDigits: 3 });
  return div(
    'event-pair',
    eventHeading(first),
    div(
      'event-path',
      eventButton(first, previews, t('先出现', 'First'), query.first),
      div('gap', icon('arrow'), t('间隔 ' + seconds + ' 秒', seconds + 's gap')),
      eventButton(then, previews, t('后出现', 'Then'), query.then),
    ),
  );
}

function momentResult(moment, previews) {
  const { segments } = moment;
  return div(
    'event-pair moment',
    eventHeading(segments[0], segments.length > 1 ? moment : null),
    div(
      'event-path moment-path',
      ...segments.map((hit, i) =>
        eventButton(hit, previews, t('播放片段 ', 'Play segment ') + (i + 1), hit.text, true),
      ),
    ),
  );
}

// Offsets refer to Unicode code points in the cited text. Check the exact slice
// before applying any styling, even when a quote occurs elsewhere in the source.
function verifiedRanges(hits, supports) {
  if (!Array.isArray(supports) || !supports.length) return [];
  return hits.map((hit, i) => {
    const valid = [];
    if (typeof hit.text !== 'string' || !hit.text) return valid;
    const points = Array.from(hit.text);
    const ranges = supports
      .filter(
        (s) =>
          s?.citation === i + 1 &&
          Number.isSafeInteger(s.start) &&
          Number.isSafeInteger(s.end) &&
          s.start >= 0 &&
          s.start < s.end &&
          s.end <= points.length &&
          typeof s.quote === 'string' &&
          points.slice(s.start, s.end).join('') === s.quote,
      )
      .sort((a, b) => a.start - b.start);
    for (const { start, end } of ranges) {
      const prev = valid.at(-1);
      if (prev && start < prev.end) prev.end = Math.max(prev.end, end);
      else valid.push({ start, end });
    }
    return valid;
  });
}

function markedPassage(text, ranges, compact = false) {
  const points = Array.from(text);
  const node = el('p', { class: compact ? 'quote-preview' : 'excerpt' });
  let offset = 0;
  for (const { start, end } of ranges) {
    // Nearby lines may belong to another record. Only the full drawer shows that context.
    if (!compact) node.append(points.slice(offset, start).join(''));
    else if (offset && start > offset) node.append(' … ');
    node.append(el('mark', {}, points.slice(start, end).join('')));
    offset = end;
  }
  if (!compact) node.append(points.slice(offset).join(''));
  return node;
}

// Multi-source review has its own draft. Ordinary searches, language changes and
// keyboard shortcuts must never submit selected evidence to the media model.
const reviewItems = new Map();
const reviewButtons = new WeakMap();
let reviewDraft = '';
let reviewAnswer = null;
function clearReview() {
  if ($('batchReview') && $('modal').open) $('modal').close();
  reviewItems.clear();
  reviewDraft = '';
  reviewAnswer = null;
  updateReviewTray();
}
window.addEventListener('pagehide', clearReview);
$('clearReview').onclick = clearReview;
$('openReview').onclick = showReview;
function reviewLabel(hit) {
  return [hit.title, where(hit), hit.collection, hit.source !== hit.title ? hit.source : null]
    .filter(Boolean)
    .join(' · ');
}
function paintPicker(button) {
  const hit = reviewButtons.get(button);
  const picked = reviewItems.has(hit.id);
  const samePage =
    !picked &&
    hit.modality === 'pdf' &&
    [...reviewItems.values()].some((s) => s.document_id === hit.document_id && s.page === hit.page);
  const full = !picked && reviewItems.size >= 6;
  const caption = picked
    ? t('移出核对', 'Deselect')
    : samePage
      ? t('本页已选', 'Page selected')
      : full
        ? t('最多 6 个', 'Limit of 6')
        : t('加入核对', 'Select for review');
  button.disabled = !canReview() || full || samePage;
  button.title = caption + ' · ' + reviewLabel(hit);
  button.setAttribute('aria-label', button.title);
  button.setAttribute('aria-pressed', picked);
  button.replaceChildren(icon(picked || samePage ? 'check' : 'plus'), el('span', {}, caption));
}
function updateReviewTray() {
  $('reviewTray').hidden = state.view === 'chat' || !canReview() || !reviewItems.size;
  $('reviewCount').textContent = t('已选 ', 'Selected ') + reviewItems.size + ' / 6';
  document.querySelectorAll('.review-picker').forEach(paintPicker);
}
function reviewPicker(hit, wide = false) {
  if (state.view === 'chat' || !canReview() || !hit.document_id || !reviewable(hit)) return null;
  const button = btn(
    null,
    '',
    null,
    () => {
      if (!canReview() || button.disabled) return;
      if (!reviewItems.delete(hit.id)) reviewItems.set(hit.id, hit);
      reviewAnswer = null;
      if (!reviewItems.size) clearReview();
      else updateReviewTray();
    },
    'review-picker button ' + (wide ? 'outline' : 'quiet'),
  );
  reviewButtons.set(button, hit);
  paintPicker(button);
  return button;
}
function selectable(hit, content, css) {
  const picker = reviewPicker(hit);
  return picker ? div('selectable ' + css, content, picker) : content;
}
function accessContext(status) {
  return JSON.stringify([
    status.tenant,
    status.allowed_collections,
    status.write,
    status.perception,
    status.version,
  ]);
}
function checkedReview(result) {
  const citations = result?.citations;
  if (
    result?.grounded !== true ||
    !Array.isArray(citations) ||
    typeof result.answer !== 'string' ||
    citations.some((hit) => !reviewItems.has(hit?.id))
  )
    return { grounded: false };
  const cited = new Set();
  for (const ref of result.answer.matchAll(/\[(\d+)\]/g)) {
    const hit = citations[Number(ref[1]) - 1];
    if (!hit || ref[1].startsWith('0')) return { grounded: false };
    cited.add(hit.id);
  }
  if (cited.size !== reviewItems.size) return { grounded: false };
  return {
    grounded: true,
    answer: result.answer,
    citations: citations.map((s) => reviewItems.get(s.id)),
  };
}
function showReview() {
  if (!canReview() || !reviewItems.size) return;
  const modal = $('modal');
  const list = el('div', {
    class: 'review-list',
    role: 'region',
    tabIndex: 0,
    'aria-label': t('已选证据', 'Selected evidence'),
  });
  const query = el('textarea', {
    rows: 3,
    maxLength: 4096,
    value: reviewDraft,
    'aria-describedby': 'reviewPrivacy',
    placeholder: t(
      '这些资料的共同点和差异是什么？',
      'What do these sources have in common? How do they differ?',
    ),
  });
  const warning = el('p', { id: 'reviewPrivacy', role: 'note' }, $('mediaNotice').textContent.trim());
  const error = el('div', { class: 'danger', role: 'alert' });
  const response = el('div', { 'aria-live': 'polite', class: 'review-answer' });
  const reset = t('清空', 'Clear all');
  const sendLabel = () => t('发送并核对', 'Send for review') + ' (' + reviewItems.size + ')';
  const send = btn(null, sendLabel(), null, submitReview, 'button primary');
  send.setAttribute('aria-describedby', 'reviewPrivacy');
  const clear = btn(reset, reset, null, clearReview);
  const body = div(
    'modal-body',
    small(
      t(
        '选择 2–6 个媒体片段或文档页。回答须逐一引用所选证据。',
        'Choose 2–6 media segments or pages. The answer must cite every selection.',
      ),
    ),
    list,
    label(t('核对问题', 'Question'), query),
    warning,
    error,
    div('actions', clear, send),
    response,
  );
  body.id = 'batchReview';
  const controller = new AbortController();
  modal.addEventListener('close', () => controller.abort(), { once: true });
  function open(hit) {
    modal.close();
    details(hit);
  }
  function draw() {
    list.replaceChildren();
    send.title = sendLabel();
    send.setAttribute('aria-label', send.title);
    send.replaceChildren(icon('review'), send.title);
    for (const hit of reviewItems.values()) {
      const title = reviewLabel(hit);
      const show = btn(null, t('查看 ', 'View ') + title, null, () => open(hit), 'related');
      const citation = reviewAnswer?.citations?.findIndex((c) => c.id === hit.id);
      show.append(
        badge(hit),
        div(
          'file-info',
          el(
            'b',
            { class: 'truncate' },
            (citation >= 0 ? '[' + (citation + 1) + '] ' : '') + hit.title,
          ),
          small(
            [where(hit), hit.collection, hit.source !== hit.title ? hit.source : null]
              .filter(Boolean)
              .join(' · '),
          ),
        ),
        icon('right'),
      );
      const remove = btn(
        null,
        t('移除 ', 'Remove ') + title,
        'close',
        () => {
          reviewItems.delete(hit.id);
          reviewAnswer = null;
          if (!reviewItems.size) return clearReview();
          updateReviewTray();
          draw();
          list.querySelector('button').focus();
        },
        'icon',
      );
      list.append(div('linked', show, remove));
    }
    send.disabled = reviewItems.size < 2 || !query.value.trim();
    response.replaceChildren();
    if (reviewAnswer)
      response.append(
        answerCard(
          reviewAnswer.grounded
            ? reviewAnswer
            : {
                grounded: false,
                citations: [],
                answer: t(
                  '未能逐一核实所选证据，无法给出联合结论。',
                  'Not every selection could be verified. No joint conclusion is available.',
                ),
              },
          true,
          open,
        ),
      );
  }
  query.oninput = () => {
    reviewDraft = query.value;
    error.textContent = '';
    if (reviewAnswer) {
      reviewAnswer = null;
      draw();
    }
    send.disabled = reviewItems.size < 2 || !reviewDraft.trim();
  };
  async function submitReview() {
    const ids = [...reviewItems.keys()];
    const question = query.value.trim();
    if (send.disabled || !canReview() || !question || ids.length < 2 || ids.length > 6) return;
    const { signal } = controller;
    const auth = accessContext(state.status);
    const scope = state.scope;
    if (reviewAnswer) {
      reviewAnswer = null;
      draw();
    }
    const busy = [...body.querySelectorAll('button,textarea')];
    busy.forEach((node) => (node.disabled = true));
    send.textContent = t('正在核对…', 'Reviewing…');
    error.textContent = '';
    try {
      const current = await api('/api/status', { signal });
      if (signal.aborted || !modal.open || !body.isConnected) return;
      if (
        !canReview() ||
        accessContext(current) !== auth ||
        scope !== state.scope ||
        ids.some((id) => !reviewItems.has(id))
      ) {
        clearReview();
        notify(
          t('服务或授权已变化，已清空所选证据。', 'Access or service changed. Selection cleared.'),
        );
        refresh();
        return;
      }
      const result = await api('/api/perceive', {
        method: 'POST',
        signal,
        json: { query: question, evidence_ids: ids },
      });
      if (signal.aborted || !modal.open || !body.isConnected) return;
      reviewAnswer = checkedReview(result);
      draw();
      response.scrollIntoView({ block: 'nearest' });
    } catch (err) {
      if (!signal.aborted) error.textContent = errorText(err);
    } finally {
      busy.forEach((node) => (node.disabled = false));
      send.replaceChildren(icon('review'), sendLabel());
    }
  }
  draw();
  showModal(t('联合核对', 'Review together'), body);
}

function answerCard(result, reviewing, open) {
  const text = el('p');
  // A copied passage can contain literal keys such as [1], even at the end of a line.
  const originals = (Array.isArray(result.supports) ? result.supports : [])
    .map((span) => span?.quote)
    .filter((quote) => typeof quote === 'string' && quote.includes('['))
    .sort((a, b) => b.length - a.length);
  let rest = result.answer || '';
  while (rest) {
    const original = originals.find((quote) => rest.startsWith(quote + ' ['));
    if (original) {
      text.append(original);
      rest = rest.slice(original.length);
    }
    // Each claim ends in a server-added group such as " [1][2]" or " [1] [2]".
    const newline = rest.indexOf('\n');
    const line = newline < 0 ? rest : rest.slice(0, newline);
    const refs = line.match(/ \[[1-9]\d*\](?: ?\[[1-9]\d*\])*$/)?.[0] || '';
    text.append(line.slice(0, line.length - refs.length));
    for (const [, space, part, number] of refs.matchAll(/( ?)(\[(\d+)\])/g)) {
      const index = Number(number) - 1;
      const hit = result.citations[index];
      text.append(
        space,
        hit
          ? btn(part, t('查看引用 ', 'View citation ') + part, null, () => open(hit, index), 'cite')
          : part,
      );
    }
    if (newline < 0) break;
    text.append('\n');
    rest = rest.slice(newline + 1);
  }
  return div(
    'answer',
    el(
      'h2',
      {},
      icon(reviewing ? 'review' : 'sparks'),
      result.grounded
        ? reviewing
          ? t('原始证据解读', 'Media review')
          : t('根据资料回答', 'Answer from your files')
        : t('没有足够的证据', 'Insufficient evidence'),
    ),
    text,
  );
}

// A turn keeps its own citations locally. Only an explicit follow-up selection
// contributes evidence IDs to future requests, one per immutable file version.
function clearChat() {
  closeHistory();
  chat.task?.abort();
  chat.task = null;
  chat.turns = [];
  chat.sources = [];
  chat.stale = false;
  $('chatQuery').value = '';
  $('chatLog').replaceChildren();
  if (state.view === 'chat' && $('drawer').open) {
    detailsJob?.abort();
    $('drawer').close();
  }
  renderChat();
}

function invalidateChatScope() {
  chat.stale = true;
  if (chat.task) {
    chat.task.abort();
    chat.task = null;
    const turn = chat.turns.at(-1);
    turn.issue = 'missing';
    if (!$('chatQuery').value) $('chatQuery').value = turn.query;
  }
  renderChat();
}

function chatSource(hit, open, index) {
  const number = index == null ? '' : '[' + (index + 1) + '] ';
  const version = 'v' + hit.version;
  const segment =
    hit.modality === 'text' && Number.isSafeInteger(hit.pos)
      ? t('片段 ', 'Segment ') + (hit.pos + 1)
      : '';
  const title = [number + reviewLabel(hit), segment, version].filter(Boolean).join(' · ');
  const name = [hit.title, index == null ? '' : where(hit) || segment, !state.scope && hit.collection]
    .filter(Boolean)
    .join(' · ');
  const source = btn(
    el('span', { class: 'truncate' }, number + name),
    title,
    typeOf(hit),
    open,
    'chat-source',
  );
  source.append(el('span', { class: 'chat-version' }, version));
  return source;
}

function chatControls() {
  const draft = $('chatQuery').value.trim();
  $('chatSend').disabled = restricted() || !!chat.task || chat.stale || !draft;
  $('clearChat').disabled = !chat.turns.length && !chat.sources.length && !draft;
  $('historyOpen').hidden = restricted() || !chat.turns.length || !!chat.sources.length;
  $('historyOpen').disabled = !!chat.task;
}

function renderChatScope() {
  const n = chat.sources.length;
  const query = $('chatQuery');
  query.disabled = restricted();
  query.placeholder = n
    ? t('用资料中的关键词追问…', 'Use words from these files…')
    : t('输入问题，按 Enter 发送…', 'Ask a question…');
  $('chatRange').textContent = n
    ? t('仅在 ' + n + ' 份资料中追问', 'Limited to ' + fileCount(n))
    : t('检索范围 · ', 'Search scope · ') + scopeName();
  $('releaseChat').hidden = !n;
  $('releaseChat').disabled = !!chat.task;
  $('chatFiles').replaceChildren(...chat.sources.map((hit) => chatSource(hit, () => details(hit))));
  $('chatWarning').hidden = !chat.stale;
  $('chatWarning').textContent = chat.stale
    ? t(
        '资料已失效，请解除限制或改选资料。',
        'File unavailable. Remove the limit or select other files.',
      )
    : '';
  chatControls();
}

function selectChatSources(sources) {
  if (chat.task || restricted()) return;
  closeHistory();
  // A scope can outlive the turn that supplied it. Retain labels and identifiers only.
  chat.sources = sources.map((hit) => ({
    id: hit.id,
    document_id: hit.document_id,
    title: hit.title,
    source: hit.source,
    collection: hit.collection,
    version: hit.version,
    modality: hit.modality,
  }));
  chat.stale = false;
  renderChatScope();
  $('chatQuery').focus();
}

function chatTurn(turn) {
  const message = el('p', { class: 'chat-question' }, turn.query);
  const row = el('article', { class: 'chat-turn' }, message);
  if (turn.hits) {
    const n = turn.priorCount;
    message.append(
      el(
        'small',
        {},
        t(
          '结合 ' + n + ' 个历史问题检索',
          'Searched with ' + n + (n === 1 ? ' earlier question' : ' earlier questions'),
        ),
      ),
    );
    row.append(historyResults(turn.hits));
    appendChatFollowUp(row, turn.hits);
    return row;
  }
  if (turn.limit)
    message.append(
      el('small', {}, t('限 ' + turn.limit + ' 份资料', 'Limited to ' + fileCount(turn.limit))),
    );
  const result = turn.result;
  if (!result) {
    const issue = {
      missing: t('资料已失效，未获取回答。', 'A selected file is no longer available.'),
      scope: t(
        '引用超出所选范围，已隐藏回答。',
        'Answer hidden. A citation falls outside the selected files.',
      ),
      failed: t('暂时无法回答，请稍后重试。', 'Unable to answer. Please try again later.'),
    }[turn.issue];
    row.append(
      issue
        ? div('chat-issue', issue)
        : div('spin', icon('spin'), small(t('正在核对原文…', 'Checking sources…'))),
    );
    return row;
  }
  const open = (hit, index) => details(hit, true, turn.ranges[index]);
  row.append(answerCard(result, false, open));
  if (!result.citations.length) return row;
  const sources = div('chat-sources');
  result.citations.forEach((hit, index) => {
    sources.append(chatSource(hit, () => open(hit, index), index));
  });
  row.append(sources);
  appendChatFollowUp(row, result.citations);
  return row;
}

function appendChatFollowUp(row, hits) {
  const files = new Map();
  for (const hit of hits) {
    if (hit.id && hit.document_id && !files.has(hit.document_id)) files.set(hit.document_id, hit);
  }
  if (files.size && files.size <= 6) {
    const follow = t('在这些资料中追问', 'Follow up in these files');
    const choose = btn(
      follow,
      follow + ' · ' + fileCount(files.size),
      'chat',
      () => selectChatSources([...files.values()]),
      'button quiet chat-follow',
    );
    row.append(choose);
  }
}

function historyResults(hits) {
  const title = t('候选证据', 'Matching evidence');
  const list = div('history-results', el('h3', {}, icon('search'), title + ' · ' + hits.length));
  if (!hits.length) {
    list.append(small(t('没有找到证据。试试调整问题。', 'No matches. Try changing the questions.')));
    return list;
  }
  const multiple = new Set(hits.map((hit) => hit.document_id)).size > 1;
  hits.forEach((hit, index) => {
    const head = div('row-heading', badge(hit), el('b', { class: 'truncate' }, hit.title));
    if (where(hit)) head.append(el('span', { class: 'where' }, where(hit)));
    const body = div('result-body', head);
    if (hit.text) body.append(el('p', {}, hit.text));
    const info = div('page-info');
    if (!state.scope) info.append(el('span', { class: 'truncate' }, hit.collection));
    for (const [rank, name] of [
      [hit.scores?.question_rank, t('当前问题', 'Current')],
      [hit.scores?.history_rank, t('结合历史', 'With history')],
    ]) {
      if (Number.isSafeInteger(rank) && rank > 0)
        info.append(el('span', {}, name + ' #' + count(rank)));
    }
    const show = btn(
      null,
      title + ' ' + (index + 1) + ' · ' + reviewLabel(hit),
      null,
      () => details(hit),
      'result',
    );
    show.append(body, icon('right'));
    const meta = div('history-meta', info);
    if (multiple) {
      const one = t('只问此资料', 'Only this file');
      meta.append(
        btn(
          one,
          one + ' · ' + reviewLabel(hit),
          null,
          () => selectChatSources([hit]),
          'button quiet chat-follow',
        ),
      );
    }
    list.append(div('history-hit', show, meta));
  });
  return list;
}

function closeHistory() {
  if ($('historyForm') && $('modal').open) $('modal').close();
}

// The dialog owns the selection and request. There is no persistent history mode.
function openHistory() {
  if (state.view !== 'chat' || restricted() || chat.task || chat.sources.length || !chat.turns.length)
    return;
  const modal = $('modal');
  const controller = new AbortController();
  const scope = state.scope;
  const body = el('div', { class: 'modal-body', id: 'historyForm' });
  const choices = div('history-choices');
  const recent = chat.turns.slice(-3).map((turn) => {
    const question = turn.query.trim();
    const box = el('input', { type: 'checkbox', autocomplete: 'off', onchange: update });
    choices.append(el('label', {}, box, el('span', {}, question)));
    return { question, box };
  });
  const input = el('textarea', {
    id: 'historyQuery',
    rows: 2,
    value: $('chatQuery').value,
    autocomplete: 'off',
    'aria-describedby': 'historyCount historyError',
    oninput: update,
  });
  const counter = el('span', { class: 'muted', id: 'historyCount', role: 'status' });
  const error = el('div', { class: 'danger', id: 'historyError', role: 'alert' });
  const cancel = t('取消', 'Cancel');
  const labelText = t('检索资料', 'Find evidence');
  const search = btn(labelText, labelText, 'search', submitHistory, 'button primary');
  search.id = 'historySearch';
  body.append(
    small(
      t(
        '只向检索服务发送当前问题和勾选的 1–3 个问题。若配置了外部检索模型，它也会收到这些问题。',
        'Only your current question and 1–3 selected questions go to the search service and any configured external retrieval model.',
      ),
    ),
    choices,
    label(t('当前问题', 'Current question'), input),
    counter,
    error,
    div('actions', btn(cancel, cancel, null, closeHistory), search),
  );

  function update() {
    const query = input.value.trim();
    const prior = recent.filter(({ box }) => box.checked).map(({ question }) => question);
    const length = Array.from([query, ...prior].join('\n')).length;
    counter.textContent =
      t('已选 ' + prior.length + ' 个问题', prior.length + ' selected') +
      ' · ' +
      length +
      ' / 2048 ' +
      t('字符', 'characters');
    error.textContent =
      length > 2048
        ? t(
            '问题合计不能超过 2048 个字符，包含分隔换行。',
            'Shorten the questions to 2,048 characters in total, including line breaks.',
          )
        : '';
    search.disabled = !query || !prior.length || length > 2048;
    return { query, prior_questions: prior, ...collArg(), limit: 5 };
  }

  function active() {
    return (
      !controller.signal.aborted &&
      modal.open &&
      body.isConnected &&
      state.view === 'chat' &&
      state.scope === scope &&
      !restricted() &&
      !chat.sources.length &&
      !chat.task
    );
  }

  async function submitHistory() {
    if (!active() || search.disabled) return;
    const json = update();
    if (search.disabled) return;
    const fields = [input, search, ...recent.map(({ box }) => box)];
    fields.forEach((field) => (field.disabled = true));
    search.textContent = t('检索中…', 'Searching…');
    try {
      const hits = await api('/api/search/history', {
        method: 'POST',
        json,
        signal: controller.signal,
      });
      if (!active()) return;
      if (
        !Array.isArray(hits) ||
        hits.some((hit) => !hit?.id || !hit.document_id || (scope && hit.collection !== scope))
      ) {
        error.textContent = t(
          '无法核实检索范围，请重新检索。',
          'Unable to verify the search scope. Try again.',
        );
        return;
      }
      modal.close();
      appendTurn({ query: json.query, priorCount: json.prior_questions.length, hits });
    } catch (err) {
      if (active()) error.textContent = errorText(err);
    } finally {
      if (active()) {
        fields.forEach((field) => (field.disabled = false));
        search.replaceChildren(icon('search'), labelText);
      }
    }
  }

  modal.addEventListener('close', () => controller.abort(), { once: true });
  update();
  showModal(t('结合最近问题查资料', 'Search with recent questions'), body);
  recent[0].box.focus();
}

function renderChat(update = 'all') {
  renderChatScope();
  if (state.view !== 'chat' || restricted()) return;
  const log = $('chatLog');
  if (!chat.turns.length) {
    log.replaceChildren(
      div(
        'chat-welcome',
        el('img', { src: '/static/logo.svg', width: 44, height: 44, alt: '' }),
        el('h2', {}, t('向知识库提问', 'Ask your knowledge base')),
        small(t('点击回答中的引用可回看原文。', 'Open a citation to check the original source.')),
      ),
    );
    return;
  }
  const previous = log.scrollTop;
  const atEnd = log.scrollHeight - previous - log.clientHeight < 32;
  // Incremental updates keep earlier citations focused and avoid reading the entire log again.
  if (update === 'all') log.replaceChildren(...chat.turns.map(chatTurn));
  else if (update === 'append') {
    if (chat.turns.length === 1) log.replaceChildren();
    if (log.children.length >= 20) log.firstElementChild.remove();
    log.append(chatTurn(chat.turns.at(-1)));
  } else log.lastElementChild.replaceWith(chatTurn(chat.turns.at(-1)));
  log.querySelectorAll('.chat-follow').forEach((button) => (button.disabled = !!chat.task));
  log.scrollTop =
    update === 'append' || (update === 'finish' && atEnd) ? log.lastElementChild.offsetTop : previous;
}

function appendTurn(turn) {
  chat.turns.push(turn);
  if (chat.turns.length > 20) chat.turns.shift();
  $('chatQuery').value = '';
  renderChat('append');
  if (!turn.hits) $('chatQuery').focus();
}

async function sendChat() {
  const input = $('chatQuery');
  const query = input.value.trim();
  if (!query || restricted() || chat.task || chat.stale || state.view !== 'chat' || $('modal').open)
    return;
  const task = (chat.task = new AbortController());
  const documents = new Set(chat.sources.map((hit) => hit.document_id));
  const turn = { query, limit: documents.size };
  const args = { query, ...collArg(), limit: 6 };
  if (documents.size) args.context_ids = chat.sources.map((hit) => hit.id);
  appendTurn(turn);
  try {
    const result = await api('/api/answer', { method: 'POST', signal: task.signal, json: args });
    if (task.signal.aborted) return;
    if (
      result.citations.some(
        (hit) =>
          (args.collection && hit.collection !== args.collection) ||
          (documents.size && !documents.has(hit.document_id)),
      )
    ) {
      turn.issue = 'scope';
      return;
    }
    turn.ranges = verifiedRanges(result.citations, result.supports);
    turn.result = result;
  } catch (err) {
    if (task.signal.aborted) return;
    if (documents.size && err.status === 404) {
      invalidateChatScope();
      return;
    }
    turn.issue = 'failed';
  } finally {
    if (chat.task === task) {
      chat.task = null;
      if (turn.issue && !input.value) input.value = query;
      renderChat('finish');
    }
  }
}

window.addEventListener('pagehide', clearChat);
$('clearChat').onclick = clearChat;
$('historyOpen').onclick = openHistory;
$('releaseChat').onclick = () => selectChatSources([]);
$('chatQuery').oninput = chatControls;
$('chatQuery').onkeydown = (e) => {
  if (e.key === 'Enter' && !e.shiftKey && !e.isComposing && e.keyCode !== 229) {
    e.preventDefault();
    sendChat();
  }
};
$('chatForm').onsubmit = (e) => {
  e.preventDefault();
  sendChat();
};

function documentResult(hit, result, attachments, previews) {
  const group = el('section', { class: 'document-result', 'aria-label': hit.title }, result);
  const list = div('attachment-list');
  for (const item of attachments) {
    const scores = item.scores;
    if (scores?.seed_id !== hit.id || item.collection !== hit.collection) continue;
    const { binding, anchor_text: quote, anchor_pos, anchor_page } = scores;
    if (!binding?.text_id || binding.media_id !== item.id) continue;
    const { text_id, start, end } = binding;
    if (
      !Number.isSafeInteger(start) ||
      !Number.isSafeInteger(end) ||
      start < 0 ||
      end <= start ||
      typeof quote !== 'string' ||
      Array.from(quote).length !== end - start
    )
      continue;

    const play = ['audio', 'video'].includes(item.modality);
    const open = btn(
      null,
      (play ? t('播放附件 ', 'Play attachment ') : t('预览附件 ', 'Preview attachment ')) +
        reviewLabel(item),
      null,
      () => details(item, true, [], play),
      'related link-row',
    );
    open.append(
      item.modality === 'audio' ? badge(item) : thumbnail(item, previews),
      div(
        'file-info',
        el('b', { class: 'truncate' }, item.title),
        small([names[typeOf(item)], where(item)].filter(Boolean).join(' · ')),
      ),
      icon(play ? 'play' : 'right'),
    );
    // A link may point to a different paragraph or page in the same revision.
    const source = { id: text_id, document_id: hit.document_id, collection: hit.collection };
    const location = where({ page: anchor_page }) || t('片段 ', 'Segment ') + (anchor_pos + 1);
    const label = t('回看原文', 'View passage') + ' · ' + location;
    const link = btn(
      null,
      [label, hit.title, quote].join(' · '),
      'link',
      () => details(source, true, [{ start, end, quote }]),
      'attachment-anchor quote-preview',
    );
    link.append(el('span', {}, label), el('mark', {}, quote));
    list.append(div('attachment-item', selectable(item, open, 'pick-result'), link));
  }
  const n = list.childElementCount;
  if (n) {
    list.prepend(el('h3', {}, n + t(' 个附件', n === 1 ? ' attachment' : ' attachments')));
    group.append(list);
  } else {
    group.append(small(t('本次未返回此文档的附件。', 'No attachments returned for this document.')));
  }
  return group;
}

function pageRanks(scores) {
  if (!Array.isArray(scores?.page_ranks)) return null;
  const labels = [t('段落', 'Passage'), t('整页词频', 'Page keywords'), t('图文', 'Visual')];
  const ranks = div('page-ranks');
  labels.forEach((label, index) => {
    const rank = scores.page_ranks[index];
    if (Number.isSafeInteger(rank) && rank > 0)
      ranks.append(el('span', {}, label + ' #' + count(rank)));
  });
  return ranks.childElementCount ? ranks : null;
}

// Use the original search scope throughout a review, including after a language change.
function reviewRequest({ code, collection, required_tags }, check) {
  const expected = check.expected.trim();
  return {
    evidence_ids: [...check.selected],
    ...(collection ? { collection } : {}),
    ...(required_tags ? { required_tags } : {}),
    ...(check.media
      ? { question: check.question.trim() }
      : { code, field: check.field.trim(), ...(expected ? { expected } : {}) }),
  };
}

function reviewMatchesSelection(check, { status, citations, missing_ids, answer }, code) {
  if (
    !Array.isArray(citations) ||
    !Array.isArray(missing_ids) ||
    citations.some((hit) => !hit || !hit.evidence_id)
  )
    return false;
  const ids = new Set([...citations.map((hit) => hit.evidence_id), ...missing_ids]);
  if (ids.size !== check.selected.size || [...ids].some((id) => !check.selected.has(id))) return false;
  // A complete field needs a source span for the same identifier, even on a partial result.
  if (
    !check.media &&
    citations.some(
      (hit) =>
        typeof code !== 'string' ||
        typeof hit.code !== 'string' ||
        hit.code.toLowerCase() !== code.toLowerCase() ||
        !Number.isSafeInteger(hit.code_start) ||
        hit.code_start < 0 ||
        hit.code_end !== hit.code_start + code.length,
    )
  )
    return false;
  if (status === 'insufficient') return true;
  if (check.media) {
    return (
      status === 'observed' && !missing_ids.length && typeof answer === 'string' && !!answer.trim()
    );
  }
  const values = new Set(citations.map((row) => row.value));
  if ([...values].some((value) => typeof value !== 'string' || !value.trim())) return false;
  if (status === 'conflict') return values.size > 1;
  if (missing_ids.length || values.size !== 1) return false;
  const expected = check.expected?.trim();
  if (!expected) return status === 'consistent';
  return status === (values.has(expected) ? 'matched' : 'mismatch');
}

function staleLookup() {
  $('drawer').close();
  home();
  notify(t('所选证据已失效，请重新检索。', 'Selection unavailable. Search again.'));
}

function openLookupSource(hit) {
  const context = hit.match_source && hit.code;
  const ranges =
    hit.quote && !context ? [{ start: hit.quote_start, end: hit.quote_end, quote: hit.quote }] : [];
  const header = hit.table && sourceTools.tableHeader(hit);
  if (header) ranges.push(header);
  // A lookup table may already include the code in the cited line. Never render it twice.
  if (hit.code && (context || hit.code_end <= hit.quote_start || hit.code_start >= hit.quote_end)) {
    ranges.push({ start: hit.code_start, end: hit.code_end, quote: hit.code });
  }
  if (hit.scope || hit.table?.scope) sourceTools.addScopeRanges(hit, ranges);
  ranges.sort((a, b) => a.start - b.start);
  details({ ...hit, id: hit.evidence_id }, true, ranges);
}

function lookupSource(hit, caption, showQuote = true) {
  const codeOnly = hit.match_source && hit.code;
  const position =
    where(hit) ||
    (hit.quote
      ? t('片段内第 ', 'Segment characters ') +
        ((codeOnly ? hit.code_start : hit.quote_start) + 1) +
        '–' +
        (codeOnly ? hit.code_end : hit.quote_end) +
        t(' 字', '')
      : names[typeOf(hit)]);
  const origin = [hit.collection, t('文档修订 ', 'Revision ') + hit.version, position].join(' · ');
  const header = hit.table && sourceTools.tableHeader(hit);
  const added = hit.created_at ? new Date(hit.created_at) : null;
  const reviewed = (hit.reviewed || [])
    .map((item) =>
      item.kind === 'frame'
        ? t('画面 ', 'Frame ') + clock(item.time)
        : item.kind === 'audio'
          ? t('音频 ', 'Audio ') + where(item)
          : null,
    )
    .filter(Boolean);
  return btn(
    div(
      'lookup-copy',
      el('b', {}, hit.title),
      small(origin),
      added && Number.isFinite(+added)
        ? small(
            t('修订入库时间 ', 'Revision added ') +
              added.toLocaleString(locale) +
              (hit.scope?.effective_from
                ? ''
                : t(' · 生效时间请查原件', ' · Check the source for its effective date')),
          )
        : null,
      header
        ? small(
            t(
              '编号和字段值在同一行 · 表头「' + header.quote + '」',
              'Code and value on the same row · Header “' + header.quote + '”',
            ),
          )
        : null,
      hit.match_source === 'derived'
        ? small(t('编号来自识别或描述文字，请核对原件。', 'Code in derived text. Check the original.'))
        : null,
      reviewed.length ? small(reviewed.join(' · ')) : null,
      caption ? el('strong', {}, caption) : null,
      showQuote && hit.quote && !(header && caption) ? el('p', {}, hit.quote) : null,
    ),
    t('查看原文 ', 'Open source ') + hit.title + ' · ' + origin,
    'right',
    () => openLookupSource(hit),
    'lookup-source',
  );
}

function lookupOutcome(check, hits) {
  const { status, citations, missing_ids, answer } = check.result;
  const statuses = {
    consistent:
      check.selected.size === 1
        ? t('已找到字段值', 'Field value found')
        : t('所选片段的字段值一致', 'Selected values agree'),
    matched: t('符合预期值', 'Matches expected value'),
    mismatch: t('与预期值不符', 'Does not match expected value'),
    conflict: t('字段值有冲突', 'Conflicting values'),
    insufficient: t('证据不足', 'Insufficient evidence'),
  };
  const observed = status === 'observed';
  const box = div('lookup-outcome');
  if (observed) box.append(answerCard({ grounded: true, answer, citations }, true, openLookupSource));
  else {
    const ok = ['consistent', 'matched'].includes(status);
    box.append(el('h2', { class: ok ? 'lookup-ok' : 'danger' }, statuses[status]));
  }
  citations.forEach((hit, i) => {
    box.append(lookupSource(hit, observed ? '[' + (i + 1) + ']' : hit.code + ' · ' + hit.value));
  });
  for (const id of missing_ids) {
    const hit = hits.find((item) => item.evidence_id === id);
    const missing = check.media
      ? t('未获得完整的原件解读', 'No complete media review')
      : t('无法确认该编号对应的字段值', 'No clear field value for this code');
    box.append(lookupSource(hit, el('span', { class: 'danger' }, missing)));
  }
  return box;
}

function renderLookup({ result: { hits, truncated }, lookup, check }, task) {
  const output = $('output');
  output.replaceChildren(
    div('list-heading', el('h2', {}, t('编号匹配', 'Code matches')), small(segmentCount(hits.length))),
  );
  if (truncated && hits.length)
    output.append(
      small(
        t(
          '只显示部分结果，核对仅限选中的片段。请用标签或知识库缩小范围。',
          'Partial results. Checks cover only selected segments. Narrow by tag or collection.',
        ),
      ),
    );
  if (!hits.length) {
    output.append(
      div(
        'placeholder',
        small(
          truncated
            ? t(
                '只检查了部分资料，暂未匹配。请用标签或知识库缩小范围。',
                'No match in the checked subset. Narrow by tag or collection.',
              )
            : t(
                '没有找到匹配的片段，请核对编号、标签和知识库。',
                'No matching segments found. Check the code, tags and collection.',
              ),
        ),
      ),
    );
    return;
  }
  const selected = check.selected;
  const boxes = hits.map((hit) =>
    el('input', {
      type: 'checkbox',
      checked: selected.has(hit.evidence_id),
      'aria-label':
        t('选择 ', 'Select ') + [hit.title, where(hit), hit.collection].filter(Boolean).join(' · '),
      onchange(e) {
        if (e.target.checked) selected.add(hit.evidence_id);
        else selected.delete(hit.evidence_id);
        sync(true);
      },
    }),
  );
  const field = el('input', {
    id: 'lookupField',
    maxLength: 64,
    value: check.field,
    placeholder: t('如 处理办法', 'e.g. Remedy'),
  });
  const expected = el('input', {
    id: 'lookupExpected',
    maxLength: 160,
    value: check.expected,
    placeholder: t('如 按复位键', 'e.g. Press reset'),
  });
  const question = el('textarea', {
    id: 'lookupQuestion',
    maxLength: 1024,
    rows: 2,
    value: check.question,
    placeholder: t('需要从这些原件中核实什么？', 'What should be checked in the originals?'),
  });
  for (const [key, input] of Object.entries({ field, expected, question })) {
    input.oninput = () => {
      check[key] = input.value;
      sync(true);
    };
  }
  const media = el('input', {
    type: 'checkbox',
    checked: !!check.media,
    onchange() {
      check.media = media.checked;
      sync(true);
    },
  });
  const showMedia = canReview() && hits.some(reviewable);
  const summary = el('b');
  const fields = div(
    'lookup-fields',
    label(t('字段名', 'Field name'), field),
    label(t('预期值（可选）', 'Expected value (optional)'), expected),
  );
  const prompt = label(t('核对问题', 'Question'), question);
  const help = small('');
  const send = el('button', { class: 'button primary', type: 'submit' });
  const outcome = el('div', { id: 'lookupResult', role: 'status' });
  const controls = el(
    'fieldset',
    {},
    div(
      'lookup-panel',
      div(
        'lookup-actions',
        summary,
        showMedia
          ? el('label', {}, media, t('查看原始音画或页面', 'Review original media or pages'))
          : null,
      ),
      fields,
      prompt,
      div('lookup-actions', help, send),
    ),
    outcome,
    ...hits.map((hit, i) => div('lookup-row', el('label', {}, boxes[i]), lookupSource(hit))),
  );
  function sync(clear) {
    if (clear) {
      check.result = null;
      outcome.replaceChildren();
    }
    const n = selected.size;
    summary.textContent = t('已选 ', 'Selected ') + n + ' / 6';
    boxes.forEach((box) => (box.disabled = !box.checked && n >= 6));
    const useMedia = !!check.media;
    fields.hidden = field.disabled = expected.disabled = useMedia;
    prompt.hidden = question.disabled = !useMedia;
    const eligible = showMedia && hits.every((h) => !selected.has(h.evidence_id) || reviewable(h));
    help.textContent = useMedia
      ? eligible
        ? t(
            '提交后会将问题和所选原件发送给已配置的模型。',
            'Submitting sends your question and selected originals to the configured model.',
          )
        : t('请只选择 PDF、图片、音频或视频。', 'Select only PDFs, images, audio or video.')
      : t(
          '选择 1 至 6 个片段。编号和“字段名：值”须在同一片段的同一条目中。',
          'Choose 1–6 segments. The code and field must share an entry in each segment.',
        );
    send.textContent = useMedia ? t('核对原件', 'Review media') : t('核对字段', 'Check field');
    send.disabled = !n || (useMedia ? !eligible || !question.value.trim() : !field.value.trim());
  }
  sync(false);
  if (check.result) outcome.append(lookupOutcome(check, hits));
  const form = el('form', { id: 'lookupReview', autocomplete: 'off' }, controls);
  form.onsubmit = async (event) => {
    event.preventDefault();
    if (task.signal.aborted || controls.disabled || send.disabled || restricted()) return;
    if (!check.media && /[:：=]/.test(check.field)) {
      notify(
        t('只需填写字段名，请去掉冒号或等号。', 'Omit the colon or equals sign from the field name.'),
      );
      field.focus();
      return;
    }
    controls.disabled = true;
    check.result = null;
    outcome.replaceChildren(small(t('正在核对所选片段…', 'Checking selected segments…')));
    try {
      const result = await api('/api/review', {
        method: 'POST',
        signal: task.signal,
        json: reviewRequest(lookup, check),
      });
      if (task.signal.aborted) return;
      if (!reviewMatchesSelection(check, result, lookup.code)) {
        throw new Error(
          t('引用与编号或所选片段不符，请重新查询。', 'Code or source mismatch. Search again.'),
        );
      }
      check.result = result;
      outcome.replaceChildren(lookupOutcome(check, hits));
    } catch (err) {
      if (task.signal.aborted) return;
      if (err.status === 404) staleLookup();
      else outcome.replaceChildren(el('span', { class: 'danger' }, errorText(err)));
    } finally {
      controls.disabled = false;
    }
  };
  output.append(form);
}

function canRegroup(results) {
  const request = results?.textSearch;
  return (
    !!request &&
    state.action === 'find' &&
    !state.media &&
    !state.related &&
    request.query === $('query').value.trim() &&
    request.mode === $('mode').value &&
    request.collection === collArg().collection
  );
}

function updateGroupHint() {
  const hint = $('groupHint');
  if (hint) hint.hidden = !canRegroup(lastResults);
}

function appendGroupHint(output, results) {
  const { result: hits, grouped } = results;
  if (!results.textSearch || !hits.length || hits.some((hit) => !hit.document_id)) return;
  const files = new Set(hits.map((hit) => hit.document_id)).size;
  if (!grouped && files === hits.length) return;
  const segments = segmentCount(hits.length);
  const sources = fileCount(files);
  const message = grouped
    ? t(
        `本次显示 ${sources}，每份只取最相关的片段。`,
        `Showing one match per file (${sources}).`,
      )
    : t(
        `${segments}来自 ${sources}。每份只看一条，方便对比。`,
        `${segments} from ${sources}. Show one match per file to compare sources.`,
      );
  const action = grouped ? t('按片段重搜', 'Search by segment') : t('按文件重搜', 'Search by file');
  const button = btn(action, action, null, () => {
    if (results !== lastResults || !canRegroup(results)) return;
    // Reuse the form control and its search handler. It survives the results being replaced.
    const checkbox = $('groupByDocument');
    checkbox.focus({ preventScroll: true });
    checkbox.click();
  });
  button.setAttribute('aria-describedby', 'groupHintText');
  button.setAttribute('aria-controls', 'output');
  output.append(
    el(
      'div',
      { id: 'groupHint', hidden: !canRegroup(results) },
      el('span', { id: 'groupHintText' }, message),
      button,
    ),
  );
}

function renderResults(results, task) {
  if (results.quotes) return scopedSearch.quoteResults(results.quotes, results.result);
  if (results.ticket) return scopedSearch.ticketResults(results.ticket, results.result);
  if (results.policy) return scopedSearch.policyResults(results.policy, results.result);
  if (results.lookup) return renderLookup(results, task);
  const {
    result,
    ask,
    filter,
    reviewing,
    sequence,
    moments,
    withAttachments,
    pages,
    grouped,
    threshold,
  } = results;
  const output = $('output');
  const hits = ask ? result.citations : withAttachments ? result.hits : result;
  const ranges = ask ? verifiedRanges(hits, result.supports) : [];
  output.replaceChildren();
  if (pages) updatePageNotice();
  if (ask) output.append(answerCard(result, reviewing, (hit, i) => details(hit, true, ranges[i])));
  const title = moments
    ? t('相似时段', 'Similar moments')
    : sequence
      ? t('顺序匹配', 'Matching sequences')
      : ask
        ? t('引用来源', 'Sources')
        : pages
          ? t('PDF 页面', 'PDF pages')
          : t('检索结果', 'Results');
  const heading = div(
    'list-heading',
    el(
      'h2',
      {},
      pages && !hits.length
        ? title
        : title + ' · ' + (withAttachments ? fileCount(hits.length) : hits.length),
    ),
  );
  if (!ask && !sequence && !moments && !withAttachments && !pages) {
    const type = el(
      'select',
      { 'aria-label': t('结果类型', 'Result type'), onchange: (e) => submit(e.target.value) },
      ...Object.entries({ '': t('全部类型', 'All types'), ...names }).map(([v, label]) =>
        el('option', { value: v, selected: filter === v }, label),
      ),
    );
    heading.append(type);
  }
  if (!inTour())
    heading.append(
      btn(t('返回', 'Back'), t('返回检索首页', 'Back to search'), 'close', home, 'button quiet'),
    );
  output.append(heading);
  appendGroupHint(output, results);
  if (!hits.length) {
    if (pages) {
      output.append(
        div(
          'placeholder',
          icon('pdf'),
          el('b', {}, t('没有匹配的 PDF 页面', 'No matching PDF pages')),
          small(
            t(
              '试试其他关键词，或切换到含 PDF 的知识库。',
              'Try different keywords or a collection with PDFs.',
            ),
          ),
        ),
      );
      return;
    }
    if (!ask)
      output.append(
        div(
          'placeholder',
          icon('search'),
          el(
            'b',
            {},
            moments
              ? t('没有匹配的时段', 'No matching moments')
              : sequence
                ? t('没有匹配的片段组合', 'No matching sequences')
                : withAttachments
                  ? t('没有匹配的资料', 'No matching files')
                  : t('没有匹配的片段', 'No matching segments'),
          ),
          small(
            moments
              ? threshold > 0
                ? t(
                    '试试降低或清空整句最低相似度，或调整描述。',
                    'Try lowering or clearing the minimum query similarity, or change your description.',
                  )
                : t(
                    '试试更简短的描述，或选择含有音视频的知识库。',
                    'Try a shorter description or choose a collection with audio or video.',
                  )
              : sequence
                ? t(
                    '试试放宽最大间隔，或调整事件描述。',
                    'Try a larger gap or describe the events differently.',
                  )
                : withAttachments
                  ? t('试试其他关键词或知识库。', 'Try different keywords or another collection.')
                  : t(
                      '试试其他关键词、文件类型或知识库。',
                      'Try different keywords, a different file type or another collection.',
                    ),
          ),
        ),
      );
    return;
  }
  const previews = new IntersectionObserver(
    (entries) => {
      for (const entry of entries) {
        if (entry.isIntersecting) {
          const img = entry.target;
          previews.unobserve(img);
          loadPreview(img, img.dataset.id, task);
        }
      }
    },
    { rootMargin: '160px' },
  );
  task.signal.addEventListener('abort', () => previews.disconnect());
  hits.forEach((hit, index) => {
    if (moments) {
      output.append(momentResult(hit, previews));
      return;
    }
    if (sequence) {
      output.append(sequenceResult(hit, sequence, previews));
      return;
    }
    const showSource = grouped || withAttachments || pages;
    const origin =
      showSource && hit.source && hit.source !== hit.title
        ? hit.collection + ' · ' + hit.source
        : hit.collection;
    const description = hit.title + (showSource ? ' · ' + origin : '') + ' ' + where(hit);
    const b = btn(
      null,
      t('查看证据 ', 'View source ') + description,
      null,
      () => details(hit, true, ranges[index]),
      pages ? 'result page-result' : 'result',
    );
    const head = div(
      'row-heading',
      badge(hit),
      el('b', { class: 'truncate' }, (ask ? '[' + (index + 1) + '] ' : '') + hit.title),
    );
    if (where(hit)) head.append(el('span', { class: 'where' }, where(hit)));
    const body = div('result-body', head);
    const quotes = ranges[index];
    if (hit.text)
      body.append(quotes?.length ? markedPassage(hit.text, quotes, true) : el('p', {}, hit.text));
    const meta = div(
      pages ? 'page-info' : 'result-info',
      el('span', { class: 'truncate', title: origin }, origin),
      pages ? pageRanks(hit.scores) : small(names[typeOf(hit)]),
    );
    if (quotes?.length) {
      const n = quotes.length;
      meta.append(small(t(n + ' 处高亮', n + (n === 1 ? ' highlight' : ' highlights'))));
    }
    if (!ask && !pages && Number.isFinite(hit.score))
      meta.append(small(t('得分 ', 'Score ') + hit.score.toFixed(3)));
    body.append(meta);
    b.append(body);
    if (['image', 'video', 'pdf'].includes(hit.modality)) b.append(thumbnail(hit, previews));
    b.append(icon('right'));
    const row = selectable(hit, b, 'pick-result');
    output.append(
      withAttachments && ['text', 'pdf'].includes(hit.modality)
        ? documentResult(hit, row, result.attachments, previews)
        : row,
    );
  });
}

async function loadPreview(img, id, task) {
  try {
    const res = await api('/api/evidence/' + enc(id) + '/preview', { signal: task.signal }, true);
    img.src = task.url(await res.blob());
  } catch {
    img.hidden = true;
  }
}
function fields(items) {
  return el(
    'dl',
    {},
    ...items
      .filter(([, value]) => value != null && value !== '')
      .flatMap(([k, v]) => [el('dt', {}, k), el('dd', {}, String(v))]),
  );
}

$('drawer').addEventListener('close', () => {
  if ($('drawer').open) return;
  detailsJob?.abort();
  $('drawer').replaceChildren();
});
for (const dialog of [$('drawer'), $('modal')]) {
  dialog.addEventListener('click', (e) => {
    if (e.target !== dialog || state.uploading || dialog.ariaBusy === 'true') return;
    const r = dialog.getBoundingClientRect();
    if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom)
      dialog.close();
  });
}

async function download(doc, task, button) {
  button.disabled = true;
  try {
    const res = await api(fileUrl(doc), { signal: task.signal }, true);
    const blob = await res.blob();
    const url = task.url(blob.slice(0, blob.size, 'application/octet-stream'));
    const disposition = res.headers.get('content-disposition') || '';
    const encoded = /filename\*=utf-8''([^;]+)/i.exec(disposition);
    const quoted = /filename="([^"]+)"/i.exec(disposition);
    const filename = encoded ? decodeURIComponent(encoded[1]) : quoted?.[1] || doc.title || 'document';
    const link = el('a', { href: url, download: filename });
    link.click();
  } catch (err) {
    if (!task.signal.aborted) button.textContent = t('重试下载', 'Retry download');
  } finally {
    button.disabled = false;
  }
}
async function playback(doc, media, task, message, play = false) {
  try {
    let src = fileUrl(doc);
    if (state.token) {
      message.textContent = t('正在加载受限文件…', 'Loading protected file…');
      const res = await api(src, { signal: task.signal }, true);
      src = task.url(await res.blob());
    }
    media.onerror = () => {
      message.textContent = t(
        '此文件无法在浏览器预览，请下载原件。',
        'Preview unavailable in this browser. Download the original to open it.',
      );
    };
    if (doc.start != null) {
      media.addEventListener(
        'loadedmetadata',
        () => {
          media.currentTime = doc.start;
          if (play)
            media.play().catch(() => {
              if (!task.signal.aborted)
                message.textContent = t('请使用播放器开始播放。', 'Use the player to start playback.');
            });
        },
        { once: true },
      );
    }
    message.textContent = '';
    media.src = src;
    task.signal.addEventListener('abort', () => {
      media.removeAttribute('src');
      if (media.load) media.load();
    });
  } catch (err) {
    if (!task.signal.aborted) message.textContent = errorText(err);
  }
}
// Preserve a selection made in the original excerpt, including text split by marks.
function excerptSelection(node) {
  const selection = window.getSelection();
  if (!selection?.rangeCount || selection.isCollapsed) return null;
  const range = selection.getRangeAt(0);
  if (!node.contains(range.commonAncestorContainer)) return null;
  const before = document.createRange();
  before.selectNodeContents(node);
  before.setEnd(range.startContainer, range.startOffset);
  const length = (s) => s.replace(/\r\n?/g, '\n').length;
  const start = length(before.toString());
  return [start, start + length(range.toString())];
}
function linkButton(doc, files, excerpt) {
  const title = t('关联媒体', 'Link media');
  let pending;
  const button = btn(
    title,
    title,
    'link',
    () => {
      chooseLink(doc, files, excerptSelection(excerpt) || pending);
      pending = null;
    },
    'button quiet link-media',
  );
  button.onpointerdown = () => {
    pending = excerptSelection(excerpt);
  };
  button.onpointercancel = button.onkeydown = () => {
    pending = null;
  };
  return button;
}

// Textarea selection indices use UTF-16 with CRLF normalized to LF. The API
// counts Unicode code points in the original, unmodified segment.
function selectionOffsets(text) {
  const offsets = [0];
  let point = 0;
  for (const [token] of text.matchAll(/\r\n|./gsu)) {
    if (token === '\r\n') point++;
    else if (token.length === 2) offsets.push(null);
    offsets.push(++point);
  }
  return offsets;
}

async function changeLink(doc, text, media, error, range = null) {
  if (!canWrite() || !text.is_current || !media.is_current || text.collection !== media.collection)
    return;
  const modal = $('modal');
  if (modal.ariaBusy === 'true') return;
  const enabled = [...modal.querySelectorAll('button:enabled,select:enabled,textarea:enabled')];
  enabled.forEach((n) => (n.disabled = true));
  modal.ariaBusy = 'true';
  error.textContent = '';
  try {
    const path = '/api/bindings/' + enc(text.id) + '/' + enc(media.id);
    await api(path, range ? { method: 'PUT', json: range } : { method: 'DELETE' });
    modal.close();
    if (lastResults?.withAttachments) home();
    details(doc, true, range ? [range] : []);
  } catch (err) {
    error.textContent = errorText(err);
    enabled.forEach((n) => (n.disabled = false));
  } finally {
    modal.removeAttribute('aria-busy');
  }
}
function linkActions(confirm) {
  const cancel = t('取消', 'Cancel');
  return div(
    'actions',
    btn(cancel, cancel, null, () => $('modal').close()),
    confirm,
  );
}

function chooseLink(doc, files, initial) {
  const points = Array.from(doc.text);
  const offsets = selectionOffsets(doc.text);
  const source = el('textarea', {
    readOnly: true,
    rows: 4,
    value: doc.text,
    'aria-describedby': 'selectionNote',
  });
  const selected = el('div', { id: 'selectionNote', class: 'selected-quote', role: 'status' });
  const all = t('选择整段', 'Select all');
  const selectAll = btn(all, all, null, () => {
    source.focus();
    source.select();
    updateSelection();
  });
  const file = el(
    'select',
    {},
    el('option', { value: '' }, t('请选择文件', 'Choose a file')),
    ...files.map((f) =>
      el('option', { value: f.id }, f.title + (f.source !== f.title ? ' · ' + f.source : '')),
    ),
  );
  const target = el('select');
  const preview = div('link-preview');
  const error = el('div', { class: 'danger', role: 'alert' });
  let range = null;
  let media = null;
  let segments = [];
  let listJob, previewJob;
  const save = t('确认关联', 'Confirm link');
  const confirm = btn(
    save,
    save,
    'link',
    () => {
      if (range && media) changeLink(doc, doc, media, error, range);
    },
    'button primary',
  );
  const moreText = t('加载更多片段', 'Show more segments');
  const more = btn(moreText, moreText, 'down', loadTargets);
  const segmentField = div('link-target', label(t('媒体片段', 'Media segment'), target), more);
  segmentField.hidden = true;

  function updateSelection() {
    if (source.disabled) return;
    const start = offsets[source.selectionStart];
    const end = offsets[source.selectionEnd];
    const quote = start != null && end != null ? points.slice(start, end).join('') : '';
    range = quote.trim() ? { start, end } : null;
    selected.textContent = range
      ? t('已选 ', 'Selected ') +
        count(end - start) +
        t(' 个字符 · ', end - start === 1 ? ' character · ' : ' characters · ') +
        quote
      : t(
          '请拖动选中要关联的文字，或选择整段。',
          'Highlight the words to link or select the entire segment.',
        );
    confirm.disabled = !range || !media;
  }
  function chooseTarget() {
    previewJob?.abort();
    preview.replaceChildren();
    media = segments.find((s) => s.id === target.value) || null;
    confirm.disabled = !range || !media;
    if (!media) return;
    previewJob = job();
    if (media.modality === 'audio') {
      const player = el('audio', { controls: true, preload: 'metadata' });
      const message = small('');
      preview.append(player, message);
      playback(media, player, previewJob, message);
    } else {
      const img = el('img', { alt: media.title });
      preview.append(img);
      loadPreview(img, media.id, previewJob);
    }
  }
  async function loadTargets() {
    const chosen = files.find((f) => f.id === file.value);
    if (!chosen) return;
    listJob?.abort();
    const task = (listJob = job());
    error.textContent = '';
    segmentField.hidden = false;
    target.disabled = more.disabled = true;
    more.hidden = false;
    more.textContent = t('加载中…', 'Loading…');
    try {
      const url = '/api/documents/' + enc(chosen.id) + '/segments?limit=50&offset=' + segments.length;
      const rows = await api(url, { signal: task.signal });
      if (task.signal.aborted) return;
      if (
        rows.some(
          (s) =>
            !s.is_current ||
            s.collection !== doc.collection ||
            s.document_id !== chosen.id ||
            s.modality !== chosen.modality,
        )
      ) {
        segments = [];
        target.replaceChildren();
        chooseTarget();
        more.hidden = true;
        error.textContent = t(
          '文件已变更，请刷新后重试。',
          'This file has changed. Refresh and try again.',
        );
        return;
      }
      for (const s of rows) {
        segments.push(s);
        const caption = [t('片段 ', 'Segment ') + segments.length, where(s), s.text?.slice(0, 60)]
          .filter(Boolean)
          .join(' · ');
        target.append(el('option', { value: s.id }, caption));
      }
      more.hidden = rows.length !== 50 || segments.length >= chosen.segments;
      more.textContent = moreText;
      if (!segments.length)
        error.textContent = t('没有当前可用的片段。', 'No current segments available.');
      if (segments.length === 1 && more.hidden) {
        target.value = segments[0].id;
        segmentField.hidden = chosen.modality === 'image';
        chooseTarget();
      }
    } catch (err) {
      if (task.signal.aborted) return;
      error.textContent = errorText(err);
      more.textContent = t('重试', 'Try again');
    } finally {
      if (!task.signal.aborted) target.disabled = more.disabled = false;
    }
  }
  target.onchange = chooseTarget;
  file.onchange = () => {
    listJob?.abort();
    segments = [];
    target.replaceChildren(el('option', { value: '' }, t('请选择片段', 'Choose a segment')));
    chooseTarget();
    segmentField.hidden = true;
    error.textContent = '';
    loadTargets();
  };
  const heading = t('选取原文', 'Select text');
  source.setAttribute('aria-label', heading);
  source.onselect = source.onkeyup = source.onpointerup = source.onselectionchange = updateSelection;
  showModal(
    t('关联媒体', 'Link media'),
    div(
      'modal-body link-form',
      small([doc.collection, doc.title, where(doc)].filter(Boolean).join(' · ')),
      div('row-heading', el('b', {}, heading), selectAll),
      source,
      selected,
      label(t('同库媒体文件', 'Media in this collection'), file),
      segmentField,
      preview,
      small(
        t(
          '如果这两个片段已经关联，确认后将更新原文范围。',
          'If these segments are already linked, confirming will replace the selected text range.',
        ),
      ),
      error,
      linkActions(confirm),
    ),
  );
  if (initial) source.setSelectionRange(...initial);
  updateSelection();
  $('modal').addEventListener(
    'close',
    () => {
      listJob?.abort();
      previewJob?.abort();
    },
    { once: true },
  );
}

function renderLink(links, doc, item) {
  const { text_id, media_id, start, end } = item.scores.binding;
  const fromText = doc.id === text_id;
  const [text, media] = fromText ? [doc, item] : [item, doc];
  if (text.id !== text_id || media.id !== media_id || text.collection !== media.collection) return;
  const points = Array.from(text.text);
  if (
    !Number.isSafeInteger(start) ||
    !Number.isSafeInteger(end) ||
    start < 0 ||
    start >= end ||
    end > points.length
  )
    return;
  const quote = points.slice(start, end).join('');
  const play = fromText && ['audio', 'video'].includes(media.modality);
  const caption = [item.title, where(item), points.slice(start, Math.min(start + 40, end)).join('')]
    .filter(Boolean)
    .join(' · ');
  if (!links.childElementCount)
    links.append(
      el('h3', {}, fromText ? t('已关联媒体', 'Linked media') : t('已关联原文', 'Linked text')),
    );
  const open = btn(
    null,
    (play ? t('播放 ', 'Play ') : t('查看 ', 'View ')) + caption,
    null,
    () => details(item, true, fromText ? [] : [{ start, end }], play),
    'related link-row',
  );
  open.append(
    badge(item),
    div(
      'file-info',
      el('b', { class: 'truncate' }, item.title),
      el('span', { class: 'muted', title: quote }, quote),
    ),
    ...(where(item) ? [small(where(item))] : []),
    icon(play ? 'play' : 'right'),
  );
  const row = div('linked', open);
  if (canWrite() && text.is_current && media.is_current) {
    const remove = t('解除关联', 'Unlink');
    row.append(
      btn(
        null,
        remove + ' · ' + caption,
        'close',
        () => {
          const error = el('div', { class: 'danger', role: 'alert' });
          const confirm = btn(
            remove,
            remove,
            null,
            () => changeLink(doc, text, media, error),
            'button primary destructive',
          );
          showModal(
            t('解除关联？', 'Unlink these segments?'),
            div(
              'modal-body link-form',
              el('b', {}, [text.title, where(text)].filter(Boolean).join(' · ')),
              div('selected-quote', quote),
              div(
                'row-heading',
                badge(media),
                el('b', {}, [media.title, where(media)].filter(Boolean).join(' · ')),
              ),
              small(
                t(
                  '只解除这对片段的关联。原文和媒体文件都会保留。',
                  'This removes the link between these two segments. Both files will be kept.',
                ),
              ),
              error,
              linkActions(confirm),
            ),
          );
        },
        'icon danger',
      ),
    );
  }
  links.append(row);
}

function relatedList(doc, evidence, box, task, links, historyPanel) {
  const base = evidence
    ? '/api/evidence/' + enc(doc.id) + '/related?limit=100'
    : '/api/documents/' + enc(doc.id) + '/versions';
  api(base, { signal: task.signal })
    .then((rows) => {
      if (task.signal.aborted) return;
      if (!evidence) sourceTools.versionComparison(historyPanel, doc, rows, task);
      const others = [];
      for (const item of rows) {
        if (item.id === doc.id) continue;
        if (evidence && item.scores?.binding) renderLink(links, doc, item);
        else others.push(item);
      }
      if (!others.length) return;
      box.append(
        el('h3', {}, evidence ? t('关联片段', 'Related segments') : t('其他版本', 'Other versions')),
      );
      for (const item of others.slice(0, 12)) {
        const b = btn(
          null,
          evidence ? t('查看关联片段', 'View related segment') : t('查看版本', 'View version'),
          null,
          () => details(item, evidence),
          'related',
        );
        const note = evidence
          ? where(item) || item.collection
          : 'v' + item.version + ' · ' + localDate(item.created_at);
        b.append(
          badge(item),
          el('span', { class: 'truncate' }, item.title),
          small(note),
          icon('right'),
        );
        box.append(b);
      }
    })
    .catch(() => {
      if (task.signal.aborted) return;
      const retry = t('重试', 'Try again');
      box.replaceChildren(
        small(
          evidence
            ? t('未能读取关联片段。', 'Could not load linked segments.')
            : t('无法读取历史修订。', 'Could not load revisions.'),
        ),
        btn(retry, retry, 'retry', () => {
          links.replaceChildren();
          box.replaceChildren();
          relatedList(doc, evidence, box, task, links, historyPanel);
        }),
      );
    });
}
function browseSegments(doc, body, task) {
  const list = div('segments');
  let offset = 0;
  const more = btn(
    t('加载更多片段', 'Show more segments'),
    t('加载更多片段', 'Show more segments'),
    'down',
    load,
    'button outline more',
  );
  const status = small('');
  body.append(el('h3', {}, t('文件片段', 'File segments')), list, status, more);
  async function load() {
    more.disabled = true;
    status.textContent = t('加载中…', 'Loading…');
    try {
      const rows = await api('/api/documents/' + enc(doc.id) + '/segments?limit=20&offset=' + offset, {
        signal: task.signal,
      });
      if (task.signal.aborted) return;
      for (const hit of rows) {
        const b = btn(
          null,
          t('查看片段 ', 'View segment ') + (offset + 1) + ' ' + where(hit),
          null,
          () => details(hit),
          'related segment',
        );
        const note = where(hit) || t('片段 ', 'Segment ') + (offset + 1);
        b.append(
          el('b', {}, note),
          el('span', { class: 'truncate' }, hit.text || names[typeOf(hit)]),
          icon('right'),
        );
        list.append(selectable(hit, b, 'pick-segment'));
        offset++;
      }
      more.hidden = !rows.length || offset >= doc.segments;
      status.textContent = offset ? '' : t('无可用片段', 'No segments available');
    } catch (err) {
      if (task.signal.aborted) return;
      status.textContent = errorText(err);
      more.textContent = t('重试', 'Try again');
    } finally {
      more.disabled = false;
    }
  }
  load();
}
function showQuotes(body, text, ranges, select) {
  const title = t('引用原文', 'Quoted text');
  const heading = div('quote-nav', el('h3', {}, title));
  const passage = markedPassage(text, ranges);
  const panel = el(
    'div',
    { class: 'quote-panel', tabIndex: 0, role: 'region', 'aria-label': title },
    passage,
  );
  const marks = passage.querySelectorAll('mark');
  const position = el('span', { class: 'muted', 'aria-live': 'polite' });
  let index = 0;
  function jump(step) {
    marks[index].removeAttribute('aria-current');
    index = (index + step + marks.length) % marks.length;
    const current = marks[index];
    current.setAttribute('aria-current', 'true');
    select?.(index);
    position.textContent = index + 1 + ' / ' + marks.length;
    const room = Math.max(0, panel.clientHeight - current.offsetHeight);
    panel.scrollTop = current.offsetTop - Math.min(panel.clientHeight / 3, room / 2);
  }
  if (marks.length > 1) {
    heading.append(
      btn(null, t('上一处高亮', 'Previous highlight'), 'right', () => jump(-1), 'icon previous'),
      position,
      btn(null, t('下一处高亮', 'Next highlight'), 'right', () => jump(1), 'icon'),
    );
  }
  body.append(heading, panel);
  requestAnimationFrame(() => {
    if (panel.isConnected) jump(0);
  });
}

async function details(record, evidence = true, ranges = [], play = false) {
  const drawer = $('drawer');
  detailsJob?.abort();
  const task = (detailsJob = job());
  const citation = evidence === 'auto';
  const heading = () => (evidence ? t('原始证据', 'Source details') : t('文件详情', 'File details'));
  const title = dialogHeader(drawer, citation ? t('打开引用', 'Open citation') : heading());
  const body = div('drawer-body');
  drawer.replaceChildren(title, body);
  if (!drawer.open) drawer.showModal();
  else title.querySelector('button').focus();
  drawer.scrollTop = 0;
  // Refresh both file and evidence metadata. A previously current revision may have retired.
  let doc;
  body.append(div('spin', icon('spin')));
  try {
    if (citation) {
      // A token may still work after losing a collection. Clear older views before proceeding.
      const current = await api('/api/status', { signal: task.signal });
      if (task.signal.aborted) return;
      if (!state.status || accessContext(current) !== accessContext(state.status))
        return accessChanged();
      doc = await sourceTools.resolveCitation(record.id, task.signal);
      if (task.signal.aborted) return;
      evidence = !!doc.document_id;
      $('drawerTitle').textContent = heading();
    } else {
      const base = evidence ? '/api/evidence/' : '/api/documents/';
      doc = await api(base + enc(record.id), { signal: task.signal });
    }
    if (task.signal.aborted) return;
    if (record.evidence_id && scopedResults() && !doc.is_current) return staleLookup();
  } catch (err) {
    if (task.signal.aborted) return;
    if (citation) {
      const retry = t('重新输入', 'Enter again');
      body.replaceChildren(
        small(
          err.status === 404
            ? t(
                '无法打开这条引用。请核对编号，确认原版本仍保留且你有权查看。',
                'Citation unavailable. Check the ID, retained revisions and your access.',
              )
            : errorText(err),
        ),
        div(
          'actions',
          btn(retry, retry, 'retry', () => {
            drawer.close();
            openCitation();
          }),
        ),
      );
      return;
    }
    if (record.evidence_id && scopedResults() && err.status === 404) return staleLookup();
    if (evidence && state.view === 'chat' && err.status === 404) {
      const locked = chat.sources.some((hit) => hit.document_id === record.document_id);
      if (locked) invalidateChatScope();
      body.replaceChildren(
        small(
          locked
            ? $('chatWarning').textContent
            : t('该引用已失效。', 'This citation is no longer available.'),
        ),
      );
    } else body.replaceChildren(small(errorText(err)));
    return;
  }
  const timed = evidence && !!record.precision;
  if (timed && !scopedSearch.matchingWindow(record, doc)) return staleLookup();
  const location = timed ? scopedSearch.timeRange(record) : where(doc);
  body.replaceChildren(div('drawer-title', badge(doc), el('h2', {}, doc.title)));
  body.append(
    div(
      'trail',
      small(doc.collection),
      small((record.evidence_id ? t('文档修订 ', 'Revision ') : 'v') + doc.version),
      doc.retired_at ? el('b', { class: 'historical' }, t('历史版本', 'Historical revision')) : null,
      location ? el('b', { class: 'where' }, location) : null,
    ),
  );
  if (timed) {
    ranges = scopedSearch.subtitleRanges(record, doc);
    body.append(small(scopedSearch.quoteLabel(record)));
  }
  const voice = timed ? record.voice : doc.meta?.kind === 'subtitle' && doc.meta.voice;
  const speaker = scopedSearch.voiceBadge(voice);
  if (speaker) body.append(speaker);
  if (timed && !ranges.length) body.append(el('p', { class: 'timed-quote' }, record.quote));
  const verified = sourceTools.sourceRanges(record, doc, ranges);
  const highlighted = verified.length > 0;
  const visual = evidence && ['image', 'pdf'].includes(doc.modality);
  const preview =
    visual && highlighted ? sourceTools.regionPreview(doc, verified, task, record) : null;
  if (highlighted) showQuotes(body, doc.text, verified, preview?.select);
  else if (ranges.length)
    body.append(
      small(
        t(
          '当前原文与引用不一致，未标记高亮。',
          'The source differs from the citation. Highlights are unavailable.',
        ),
      ),
    );
  if (preview) body.append(preview.panel);
  else if (visual) {
    const img = el('img', { class: 'preview', alt: doc.title });
    body.append(img);
    loadPreview(img, doc.id, task);
  }
  if (['audio', 'video'].includes(doc.modality) || (!evidence && doc.modality === 'image')) {
    const kind = doc.modality === 'image' ? 'img' : doc.modality;
    const media = el(kind, {
      class: 'preview',
      controls: true,
      preload: 'metadata',
      playsInline: true,
      alt: doc.title,
    });
    const message = small('');
    body.append(media, message);
    // The evidence record may span a much wider window than the matched words.
    const from = timed ? record.start : doc.start;
    playback(timed ? { ...doc, start: from } : doc, media, task, message, play);
    if (from != null) {
      const label = timed ? scopedSearch.timeString(from) : clock(from);
      body.append(
        btn(
          t('从 ' + label + ' 播放', 'Play from ' + label),
          t('跳到命中位置', 'Jump to match'),
          'time',
          () => {
            media.currentTime = from;
            media.play().catch(() => {
              message.textContent = t(
                '请使用浏览器播放器查看。',
                'Use the player controls to start playback.',
              );
            });
          },
          'button outline',
        ),
      );
    }
  }
  if (doc.text && !highlighted)
    body.append(el('h3', {}, t('片段内容', 'Excerpt')), el('p', { class: 'excerpt' }, doc.text));
  const links = div('links');
  body.append(links);
  if (
    evidence &&
    canWrite() &&
    doc.is_current &&
    ['text', 'pdf'].includes(doc.modality) &&
    doc.text.trim()
  ) {
    const files = state.files.filter(
      (f) =>
        f.collection === doc.collection &&
        !f.retired_at &&
        f.segments &&
        ['image', 'audio', 'video'].includes(f.modality),
    );
    if (files.length) body.append(linkButton(doc, files, body.querySelector('.excerpt')));
  }
  const more = div('extras');
  for (const [key, name] of [
    ['ocr', t('识别文字', 'Recognized text')],
    ['transcript', t('转录', 'Transcript')],
    ['caption', t('描述', 'Description')],
  ]) {
    const value = doc.meta?.[key];
    if (value && typeof value === 'string' && value !== doc.text)
      more.append(el('h3', {}, name), el('p', { class: 'excerpt' }, value));
  }
  const file = evidence ? state.files.find((f) => f.id === doc.document_id) : doc;
  const tags = doc.tags || file?.tags || [];
  body.append(
    more,
    el('h3', {}, t('文件信息', 'File information')),
    fields([
      [t('类型', 'Type'), names[typeOf(doc)]],
      [t('来源', 'Source'), doc.source],
      [t('标签', 'Tags'), tags.join(t('、', ', '))],
      [t('大小', 'Size'), file ? size(file.size) : null],
      [t('添加时间', 'Added'), localDate(file?.created_at || doc.created_at)],
      [t('片段数', 'Segments'), file?.segments],
      [evidence ? t('证据 ID', 'Evidence ID') : t('文件 ID', 'File ID'), doc.id],
    ]),
  );
  const downloadButton = btn(
    t('下载原件', 'Download'),
    t('下载原件', 'Download'),
    'download',
    () => download(doc, task, downloadButton),
    'button outline',
  );
  const copy = btn(
    t('复制引用', 'Copy citation'),
    t('复制引用', 'Copy citation'),
    'copy',
    async () => {
      const name = doc.title.replace(/[\r\n\u2028\u2029]+/g, ' ');
      const ref = [name, location, doc.collection, 'v' + doc.version, doc.id]
        .filter(Boolean)
        .join(' · ');
      try {
        await navigator.clipboard.writeText(ref);
        copy.textContent = t('已复制', 'Copied');
      } catch {
        body.append(el('textarea', { readOnly: true, value: ref }));
      }
    },
    'button outline',
  );
  const url = sourceTools.citationLink(window.location.href, doc.id);
  const link = url
    ? btn(
        t('复制链接', 'Copy link'),
        t('复制原版本链接，接收人需要访问权限', 'Copy revision link. Recipients need access.'),
        'link',
        async () => {
          try {
            await navigator.clipboard.writeText(url);
            if (!task.signal.aborted) link.textContent = t('已复制链接', 'Link copied');
          } catch {
            if (task.signal.aborted) return;
            let box = body.querySelector('.citation-link');
            if (!box) {
              box = el('textarea', {
                readOnly: true,
                value: url,
                class: 'citation-link',
                'aria-label': t('原版本链接', 'Revision link'),
              });
              link.parentElement.after(box);
            }
            box.focus();
            box.select();
          }
        },
        'button outline',
      )
    : null;
  const similar = btn(
    t('找相似', 'Find similar'),
    t('查找相似片段', 'Find similar segments'),
    'search',
    () => {
      drawer.close();
      if (state.view !== 'explore') changeView('explore');
      $('query').value = '';
      state.action = 'find';
      setMedia(null, doc);
      submit();
    },
    'button outline',
  );
  const followUp =
    state.view !== 'chat' &&
    evidence &&
    (!state.scope || state.scope === doc.collection) &&
    canReview() &&
    reviewable(doc)
      ? btn(
          t('追问此片段', 'Ask about this segment'),
          t('追问此片段', 'Ask about this segment'),
          'review',
          () => {
            drawer.close();
            if (state.view !== 'explore') changeView('explore');
            state.action = 'perceive';
            $('query').value = '';
            setMedia(null, doc);
            home();
            window.scrollTo(0, 0);
            $('query').focus();
          },
          'button primary',
        )
      : null;
  body.append(
    div(
      'actions start',
      followUp,
      evidence ? reviewPicker(doc, true) : null,
      downloadButton,
      copy,
      link,
      evidence && doc.is_current ? similar : null,
    ),
  );
  const historyPanel = div('revision-area');
  if (!evidence) {
    body.append(historyPanel);
    browseSegments(doc, body, task);
  }
  const box = div('related-box');
  body.append(box);
  relatedList(doc, evidence, box, task, links, historyPanel);
}
$('language').onclick = () => {
  locale = t('en', 'zh-CN');
  try {
    localStorage.setItem(localeKey, locale);
  } catch {
    /* Keep it for this tab. */
  }
  localizeControls();
  names = modalityNames();
  setMedia(state.media, state.related);
  $('notice').hidden = true;
  navigation();
  if (restricted()) {
    refresh();
  } else if (state.view === 'chat') {
    renderChat();
  } else if (state.view === 'library') {
    renderFiles();
  } else if (lastResults) {
    // Repaint the stored response without re-uploading files or invoking the model again.
    searchJob?.abort();
    searchJob = job();
    renderResults(lastResults, searchJob);
  } else if (!$('submit').disabled) {
    home();
  }
};
localizeControls();
setMedia(null);
navigation();
receiveCitationLink();
refresh();
