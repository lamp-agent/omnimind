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
  $('firstEvent').placeholder = t('例如，红色画面', 'e.g. red scene');
  $('thenEvent').placeholder = t('例如，蓝色画面', 'e.g. blue scene');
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
  const seconds = Math.max(0, Number(value) || 0);
  const parts = [Math.floor(seconds / 60) % 60, Math.floor(seconds) % 60];
  if (seconds >= 3600) parts.unshift(Math.floor(seconds / 3600));
  const tenths = Math.floor((seconds % 1) * 10);
  return parts.map((x) => String(x).padStart(2, '0')).join(':') + (tenths ? '.' + tenths : '');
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
  view: 'explore',
  action: 'find',
  media: null,
  related: null,
  fileType: '',
  uploading: false,
};
const canReview = () => state.status?.perception === true;
const reviewable = (doc) => ['image', 'pdf', 'audio', 'video'].includes(doc.modality);
const allowedCollections = () => {
  const allowed = state.status?.allowed_collections;
  return Array.isArray(allowed) ? allowed : null;
};
const canWrite = () => !!state.status?.write && allowedCollections()?.length !== 0;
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
    ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') ||
    (e.key === '/' && !['INPUT', 'TEXTAREA', 'SELECT'].includes(e.target.tagName))
  ) {
    e.preventDefault();
    navOpen(false);
    if (state.view !== 'explore') changeView('explore');
    focusQuery();
  }
});

function navigation() {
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
  $('import').hidden = $('newShelf').hidden = !canWrite();
  $('fileCount').textContent = s ? count(s.documents) : '';
  $('location').textContent =
    state.view === 'explore' ? t('知识检索', 'Search') : t('文件管理', 'Files');
  $('scope').textContent = scopeName();
  $('scope').title = scopeName();
  for (const section of ['explore', 'library']) {
    $(section).setAttribute('aria-current', section === state.view ? 'page' : 'false');
  }
  const shelves = [{ name: '', documents: s?.documents }, ...state.collections];
  $('shelves').replaceChildren(
    ...shelves.map((c) => {
      const name = c.name || t('全部知识库', 'All collections');
      const b = btn(
        null,
        name,
        c.name ? 'folder' : 'stack',
        () => {
          navOpen(false);
          if (c.name === state.scope) return;
          state.scope = c.name;
          if (state.action === 'perceive' && state.related) setMedia(null);
          state.fileType = '';
          $('filter').value = '';
          navigation();
          window.scrollTo(0, 0);
          if (state.view === 'library') renderFiles();
          else if (state.action === 'find' && $('searchView').classList.contains('active')) submit();
          else home();
        },
        'shelf',
      );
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
  refreshJob?.abort();
  const job = (refreshJob = new AbortController());
  try {
    const [status, collections, files] = await Promise.all(
      ['status', 'collections', 'documents'].map((path) =>
        api('/api/' + path, { signal: job.signal }),
      ),
    );
    if (job.signal.aborted) return;
    Object.assign(state, { status, collections, files });
    if (state.scope && !collections.some((c) => c.name === state.scope)) state.scope = '';
    navigation();
    if (state.view === 'explore') home();
    else renderFiles();
  } catch (err) {
    if (job.signal.aborted) return;
    Object.assign(state, { status: null, collections: [], files: [], scope: '' });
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
    $(state.view === 'explore' ? 'output' : 'documents').replaceChildren(message);
    if (err.status === 401 && !$('modal').open) connect();
  }
}
function changeView(view) {
  navOpen(false);
  state.view = view;
  navigation();
  $('searchView').hidden = view !== 'explore';
  $('filesView').hidden = view !== 'library';
  resetSearch();
  window.scrollTo(0, 0);
  if (restricted()) {
    refresh();
    return;
  }
  if (view === 'explore') home();
  else renderFiles();
}
$('explore').onclick = () => changeView('explore');
$('library').onclick = () => changeView('library');
$('refresh').onclick = refresh;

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
  if (state.uploading) e.preventDefault();
});
function connect() {
  const s = state.status;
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
      $('modal').close();
      state.scope = state.fileType = $('filter').value = $('query').value = '';
      $('firstEvent').value = $('thenEvent').value = '';
      $('eventGap').value = '60';
      state.status = null;
      state.collections = [];
      state.files = [];
      $('stats').replaceChildren();
      $('documents').replaceChildren();
      $('types').replaceChildren();
      setMedia(null);
      resetSearch();
      navigation();
      refresh();
    },
  });
  if (s)
    form.append(
      fields([
        [t('工作空间', 'Workspace'), s.tenant],
        [t('编码器', 'Encoder'), s.encoder],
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
function renderFiles() {
  const docs = inScope();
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
function listFiles(limit = 50) {
  const filter = $('filter').value.toLowerCase().trim();
  const docs = inScope()
    .filter(
      (f) =>
        (!state.fileType || state.fileType === f.modality) &&
        [f.title, ...(f.tags || [])].some((s) => s.toLowerCase().includes(filter)),
    )
    .sort((a, b) => new Date(b.created_at) - new Date(a.created_at));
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
  const confirm = el(
    'button',
    {
      class: 'button destructive',
      onclick: async () => {
        confirm.disabled = true;
        try {
          await api('/api/documents/' + enc(doc.id), { method: 'DELETE' });
          $('modal').close();
          notify(t('文件已删除', 'File deleted'));
          await refresh();
        } catch (err) {
          confirm.disabled = false;
          warning.textContent = errorText(err);
        }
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
          `将从「${doc.collection}」删除「${doc.title}」及其全部历史版本，是否继续？`,
          `Delete “${doc.title}” and all its versions from “${doc.collection}”?`,
        ),
      ),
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
function upload(initial = [], create = false) {
  if (!canWrite()) return;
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
  const allowed = allowedCollections();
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
      { required: true },
      el(
        'option',
        { value: '', disabled: true },
        t('请选择已授权的知识库', 'Select an authorized collection'),
      ),
      ...allowed.map((name) => el('option', { value: name }, name)),
    );
    collection.value = selected;
  } else {
    names = el(
      'datalist',
      { id: 'destinations' },
      ...state.collections.map((c) => el('option', { value: c.name })),
    );
    collection = el('input', {
      required: true,
      placeholder: t('输入新名称或选择已有知识库', 'Choose a collection or enter a new name'),
      maxLength: 80,
      value: create
        ? ''
        : state.scope ||
          (state.collections.length > 1
            ? ''
            : state.collections[0]?.name || t('默认知识库', 'My collection')),
    });
    collection.setAttribute('list', 'destinations');
  }
  const tags = el('input', {
    maxLength: 4096,
    placeholder: t('如 产品、手册（以逗号分隔）', 'Enter tags separated by commas'),
  });
  const warning = div('danger');
  const report = div('upload-report');
  const submit = el(
    'button',
    { type: 'submit', class: 'button primary' },
    t('上传并索引', 'Upload and index'),
  );
  const cancel = btn(t('取消', 'Cancel'), t('取消', 'Cancel'), null, () => $('modal').close());
  function draw() {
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
    { class: 'modal-body' },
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
    label(t('标签（可选）', 'Tags (optional)'), tags),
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
    let i = 0;
    const rows = [...report.children];
    for (const file of files) {
      submit.textContent = t('索引中 ', 'Indexing ') + ++i + ' / ' + files.length;
      const formData = new FormData();
      formData.set('file', file);
      formData.set('collection', target);
      formData.set('tags', tags.value.replace(/[，、]/g, ','));
      try {
        await api('/api/documents', { method: 'POST', body: formData });
        rows[i - 1].replaceChildren(el('span', { class: 'truncate' }, file.name), icon('check'));
      } catch (err) {
        failed.push([file, errorText(err)]);
      }
    }
    const n = files.length - failed.length;
    if (n) {
      state.scope = target;
      state.fileType = $('filter').value = '';
      await refresh();
      if (!failed.length) $('modal').close();
      if (!failed.length) {
        state.uploading = false;
        notify(t('已索引 ' + n + ' 份资料', 'Indexed ' + fileCount(n)));
        return;
      }
    }
    state.uploading = false;
    controls.forEach((x) => (x.disabled = false));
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
  searchJob?.abort();
  $('output').replaceChildren();
  $('searchView').classList.remove('active');
  $('submit').disabled = false;
}
const isSequence = () => state.action === 'find' && $('mode').value === 'sequence';
function focusQuery() {
  $(isSequence() ? 'firstEvent' : 'query').focus();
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
  $('mode').options[1].disabled = $('sequence').disabled = attached;
  if (attached && $('mode').selectedOptions[0].disabled) $('mode').value = 'hybrid';
  const sequence = isSequence();
  $('events').disabled = $('events').hidden = !sequence;
  $('query').hidden = $('search').noValidate = sequence;
  $('attach').hidden = sequence || state.action === 'ask' || (reviewing && !!related);
  $('mediaNotice').hidden = !reviewing;
  if (reviewing) {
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
  setMedia(state.media, state.related);
  if (isSequence() !== wasSequence) {
    if (!restricted()) home();
    focusQuery();
  }
};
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
  if (isSequence() && !restricted()) home();
  setMedia(files[0]);
  $('query').focus();
});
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
async function submit(filter = '') {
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
  if (isSequence() && !sequence) {
    home();
    return;
  }
  if (!sequence && !query && !media && !related) {
    home();
    $('query').focus();
    return;
  }
  const run = () => submit(filter);
  resetSearch();
  const task = (searchJob = job());
  $('searchView').classList.add('active');
  window.scrollTo(0, 0);
  const output = $('output');
  $('submit').disabled = true;
  const args = { query, ...collArg(), limit: reviewing ? (related ? 1 : 4) : ask ? 6 : 20 };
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
    if (sequence) result = await api('/api/search/sequence', { ...req, json: sequence });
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
    lastResults = { result, ask, filter, reviewing, sequence };
    renderResults(lastResults, task);
  } catch (err) {
    if (!task.signal.aborted)
      output.replaceChildren(
        div(
          'placeholder',
          small(errorText(err)),
          btn(t('重试', 'Try again'), t('重试', 'Try again'), 'retry', run),
        ),
      );
  } finally {
    if (!task.signal.aborted) $('submit').disabled = false;
  }
}

function sequenceResult({ first, then, gap }, query, previews) {
  const seconds = gap.toLocaleString(locale, { maximumFractionDigits: 3 });
  function segment(hit, order, prompt) {
    const title = [order, prompt, hit.title, where(hit)].join(' · ');
    const button = btn(null, title, null, () => details(hit), 'event-link');
    if (hit.modality === 'video') {
      const img = el('img', { class: 'thumb', alt: '' });
      img.dataset.id = hit.id;
      button.append(img);
      previews.observe(img);
    } else button.append(badge(hit));
    button.append(
      div(
        'result-body',
        div('row-heading', small(order), el('b', { class: 'truncate' }, prompt)),
        el('span', { class: 'where' }, where(hit)),
      ),
      icon('right'),
    );
    return button;
  }
  return div(
    'event-pair',
    div(
      'row-heading',
      badge(first),
      el('b', { class: 'truncate', title: first.title }, first.title),
      el('span', { class: 'muted truncate' }, first.collection),
    ),
    div(
      'event-path',
      segment(first, t('先出现', 'First'), query.first),
      div('gap', icon('arrow'), t('间隔 ' + seconds + ' 秒', seconds + 's gap')),
      segment(then, t('后出现', 'Then'), query.then),
    ),
  );
}

function renderResults({ result, ask, filter, reviewing, sequence }, task) {
  const output = $('output');
  const hits = ask ? result.citations : result;
  output.replaceChildren();
  if (ask) {
    const text = el('p');
    for (const part of (result.answer || '').split(/(\[\d+\])/g)) {
      const ref = part.match(/^\[(\d+)\]$/);
      const hit = ref ? hits[Number(ref[1]) - 1] : null;
      text.append(
        hit
          ? btn(part, t('查看引用 ', 'View citation ') + part, null, () => details(hit), 'cite')
          : part,
      );
    }
    output.append(
      div(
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
      ),
    );
  }
  const title = sequence
    ? t('顺序匹配', 'Matching sequences')
    : ask
      ? t('引用来源', 'Sources')
      : t('检索结果', 'Results');
  const heading = div('list-heading', el('h2', {}, title + ' · ' + hits.length));
  if (!ask && !sequence) {
    const type = el(
      'select',
      { 'aria-label': t('结果类型', 'Result type'), onchange: (e) => submit(e.target.value) },
      ...Object.entries({ '': t('全部类型', 'All types'), ...names }).map(([v, label]) =>
        el('option', { value: v, selected: filter === v }, label),
      ),
    );
    heading.append(type);
  }
  heading.append(
    btn(t('返回', 'Back'), t('返回检索首页', 'Back to search'), 'close', home, 'button quiet'),
  );
  output.append(heading);
  if (!hits.length) {
    if (!ask)
      output.append(
        div(
          'placeholder',
          icon('search'),
          el(
            'b',
            {},
            sequence
              ? t('没有匹配的片段组合', 'No matching sequences')
              : t('没有匹配的片段', 'No matching segments'),
          ),
          small(
            sequence
              ? t(
                  '试试放宽最大间隔，或调整事件描述。',
                  'Try a larger gap or describe the events differently.',
                )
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
    if (sequence) {
      output.append(sequenceResult(hit, sequence, previews));
      return;
    }
    const b = btn(
      null,
      t('查看证据 ', 'View source ') + hit.title + ' ' + where(hit),
      null,
      () => details(hit),
      'result',
    );
    const head = div(
      'row-heading',
      badge(hit),
      el('b', { class: 'truncate' }, (ask ? '[' + (index + 1) + '] ' : '') + hit.title),
    );
    if (where(hit)) head.append(el('span', { class: 'where' }, where(hit)));
    const body = div('result-body', head);
    if (hit.text) body.append(el('p', {}, hit.text));
    const meta = div(
      'result-info',
      el('span', { class: 'truncate' }, hit.collection),
      small(names[typeOf(hit)]),
    );
    if (!ask && Number.isFinite(hit.score))
      meta.append(small(t('得分 ', 'Score ') + hit.score.toFixed(3)));
    body.append(meta);
    b.append(body);
    if (['image', 'video', 'pdf'].includes(hit.modality)) {
      const img = el('img', { class: 'thumb', alt: '' });
      img.dataset.id = hit.id;
      b.append(img);
      previews.observe(img);
    }
    b.append(icon('right'));
    output.append(b);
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
    if (e.target !== dialog || state.uploading) return;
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
async function playback(doc, media, task, message) {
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
function relatedList(doc, evidence, box, task) {
  const base = evidence
    ? '/api/evidence/' + enc(doc.id) + '/related'
    : '/api/documents/' + enc(doc.id) + '/versions';
  api(base, { signal: task.signal })
    .then((rows) => {
      if (task.signal.aborted) return;
      const others = rows.filter((item) => item.id !== doc.id);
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
      /* Additional context is optional for a single citation. */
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
        list.append(b);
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
async function details(record, evidence = true) {
  const drawer = $('drawer');
  detailsJob?.abort();
  const task = (detailsJob = job());
  const title = dialogHeader(
    drawer,
    evidence ? t('原始证据', 'Source details') : t('文件详情', 'File details'),
  );
  const body = div('drawer-body');
  drawer.replaceChildren(title, body);
  if (!drawer.open) drawer.showModal();
  else title.querySelector('button').focus();
  drawer.scrollTop = 0;
  let doc = record;
  if (evidence) {
    body.append(div('spin', icon('spin')));
    try {
      doc = await api('/api/evidence/' + enc(record.id), { signal: task.signal });
      if (task.signal.aborted) return;
    } catch (err) {
      if (!task.signal.aborted) body.replaceChildren(small(errorText(err)));
      return;
    }
  }
  body.replaceChildren(div('drawer-title', badge(doc), el('h2', {}, doc.title)));
  body.append(
    div(
      'trail',
      small(doc.collection),
      small('v' + doc.version),
      where(doc) ? el('b', { class: 'where' }, where(doc)) : null,
    ),
  );
  if (evidence && ['image', 'pdf'].includes(doc.modality)) {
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
    playback(doc, media, task, message);
    if (doc.start != null)
      body.append(
        btn(
          t('从 ' + clock(doc.start) + ' 播放', 'Play from ' + clock(doc.start)),
          t('跳到命中位置', 'Jump to match'),
          'time',
          () => {
            media.currentTime = doc.start;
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
  if (doc.text)
    body.append(el('h3', {}, t('片段内容', 'Excerpt')), el('p', { class: 'excerpt' }, doc.text));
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
  const file = state.files.find((f) => f.id === (doc.document_id || doc.id));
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
      const ref = [doc.title, where(doc), doc.collection, 'v' + doc.version, doc.id]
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
    evidence && canReview() && reviewable(doc)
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
  body.append(div('actions start', followUp, downloadButton, copy, evidence ? similar : null));
  if (!evidence) browseSegments(doc, body, task);
  const box = div('related-box');
  body.append(box);
  relatedList(doc, evidence, box, task);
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
refresh();
