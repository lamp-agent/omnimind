'use strict';

// File names, metadata, and all strings from the API are plain text.
const $ = (id) => document.getElementById(id);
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
const names = { text: '文档', pdf: 'PDF', image: '图片', audio: '音频', video: '视频' };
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
  return Number.isNaN(+date) ? '' : date.toLocaleDateString('zh-CN');
}
const count = (n) => (n || 0).toLocaleString('zh-CN');
function clock(value) {
  const seconds = Math.max(0, Number(value) || 0);
  const parts = [Math.floor(seconds / 60) % 60, Math.floor(seconds) % 60];
  if (seconds >= 3600) parts.unshift(Math.floor(seconds / 3600));
  const tenths = Math.floor((seconds % 1) * 10);
  return parts.map((x) => String(x).padStart(2, '0')).join(':') + (tenths ? '.' + tenths : '');
}
function where(hit) {
  if (hit.start != null) return clock(hit.start) + (hit.end != null ? ' – ' + clock(hit.end) : '');
  if (hit.page != null) return '第 ' + hit.page + ' 页';
  return '';
}
const state = {
  token: '',
  status: null,
  collections: [],
  files: [],
  scope: '',
  view: 'explore',
  ask: false,
  media: null,
  related: null,
  fileType: '',
  uploading: false,
};
const canWrite = () => !!state.status?.write;
const restricted = () => !state.status;
const scopeName = () => state.scope || '全部知识库';
const inScope = () => state.files.filter((file) => !state.scope || file.collection === state.scope);
const collArg = () => (state.scope ? { collection: state.scope } : {});
const fileUrl = (file) => '/api/documents/' + enc(file.document_id || file.id) + '/content';
const errorText = (error) =>
  error instanceof TypeError ? '连接失败，请检查服务是否可用。' : error.message;
let searchJob;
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
        401: '请检查访问令牌。',
        403: '当前身份没有操作权限。',
        404: '找不到该资源，请刷新后重试。',
        413: '文件超出服务限制。',
        429: '请求过于频繁，请稍后重试。',
      }[res.status] ||
      detail ||
      '请求未完成 (HTTP ' + res.status + ')';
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
    $('query').focus();
  }
});

function navigation() {
  const s = state.status;
  $('tenant').textContent = s?.tenant || '连接设置';
  $('status').textContent = s
    ? (s.write ? '可读写' : '只读') + ' · ' + count(s.segments) + ' 个片段'
    : '未连接';
  $('status').classList.toggle('ok', !!s);
  $('identity').title = '连接设置';
  $('identity').setAttribute('aria-label', '连接设置');
  $('import').hidden = $('newShelf').hidden = !canWrite();
  $('fileCount').textContent = s ? count(s.documents) : '';
  $('location').textContent = state.view === 'explore' ? '知识检索' : '文件管理';
  $('scope').textContent = scopeName();
  $('scope').title = scopeName();
  for (const section of ['explore', 'library']) {
    $(section).setAttribute('aria-current', section === state.view ? 'page' : 'false');
  }
  const shelves = [{ name: '', documents: s?.documents }, ...state.collections];
  $('shelves').replaceChildren(
    ...shelves.map((c) => {
      const name = c.name || '全部知识库';
      const b = btn(
        null,
        name,
        c.name ? 'folder' : 'stack',
        () => {
          navOpen(false);
          if (c.name === state.scope) return;
          state.scope = c.name;
          state.fileType = '';
          $('filter').value = '';
          navigation();
          window.scrollTo(0, 0);
          if (state.view === 'library') renderFiles();
          else if ($('searchView').classList.contains('active')) submit();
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
      el('b', {}, '连接知识库'),
      small(errorText(err)),
      btn('连接设置', '连接设置', 'gear', connect, 'button outline'),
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
    btn(null, '关闭', 'close', () => modal.close(), 'icon'),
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
    placeholder: '未配置令牌的本地服务可留空',
    autocomplete: 'off',
  });
  const form = el('form', {
    class: 'modal-body',
    onsubmit: (e) => {
      e.preventDefault();
      state.token = token.value.trim();
      $('modal').close();
      state.scope = state.fileType = $('filter').value = $('query').value = '';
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
        ['工作空间', s.tenant],
        ['编码器', s.encoder],
        ['版本', s.version],
        ['权限', s.write ? '可读写' : '只读'],
      ]),
    );
  form.append(
    label('访问令牌', token),
    small('只在当前页面中使用，刷新后自动清除。'),
    div(
      'actions',
      btn('取消', '取消', null, () => $('modal').close()),
      el('button', { class: 'button primary' }, '连接'),
    ),
  );
  showModal('连接设置', form);
}
$('identity').onclick = connect;

function emptyLibrary() {
  if (!canWrite())
    return div(
      'placeholder',
      icon('folder'),
      el('b', {}, '暂无可浏览的文件'),
      small('请联系知识库管理员添加资料。'),
    );
  return btn(null, '上传文件，创建知识库', null, () => upload(), 'drop-zone');
}
function home() {
  resetSearch();
  const files = inScope();
  if (!files.length) {
    const panel = emptyLibrary();
    if (canWrite()) {
      panel.append(
        div('cloud', icon('upload')),
        div('drop-copy', el('b', {}, '上传第一份资料'), small('拖放文件到此处，或点击选择文件')),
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
      el('h2', {}, '最近添加'),
      btn('全部文件', '查看全部文件', 'arrow', () => changeView('library'), 'button quiet reverse'),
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
  if (full) button.append(div('file-count', count(doc.segments) + ' 个片段'));
  button.append(div('file-size', size(doc.size)), div('file-date', when), icon('right'));
  return div(
    'file-row',
    button,
    full && canWrite()
      ? btn(null, '删除 ' + doc.title, 'remove', () => remove(doc), 'icon danger')
      : null,
  );
}
function renderFiles() {
  const docs = inScope();
  $('stats').textContent =
    count(docs.length) +
    ' 份文件 · ' +
    count(docs.reduce((n, f) => n + f.segments, 0)) +
    ' 个片段 · ' +
    size(docs.reduce((n, f) => n + f.size, 0));
  $('types').replaceChildren(
    el(
      'select',
      {
        'aria-label': '文件类型',
        onchange: (e) => {
          state.fileType = e.target.value;
          listFiles();
        },
      },
      ...Object.entries({ '': '全部类型', ...names }).map(([v, label]) =>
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
      el('b', {}, inScope().length ? '没有匹配的文件' : '知识库中还没有文件'),
    );
    if (!inScope().length && canWrite())
      empty.append(btn('上传文件', '上传文件', 'upload', () => upload(), 'button outline'));
    list.replaceChildren(empty);
    return;
  }
  list.replaceChildren(...docs.slice(0, limit).map((doc) => fileRow(doc, true)));
  if (docs.length > limit)
    list.append(
      btn('加载更多', '加载更多', 'down', () => listFiles(limit + 50), 'button outline more'),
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
          notify('文件已删除');
          await refresh();
        } catch (err) {
          confirm.disabled = false;
          warning.textContent = errorText(err);
        }
      },
    },
    '确认删除',
  );
  const warning = div('danger', '');
  showModal(
    '删除文件',
    div(
      'modal-body',
      el(
        'p',
        {},
        '将从「' + doc.collection + '」删除「' + doc.title + '」及其全部历史版本，是否继续？',
      ),
      warning,
      div(
        'actions',
        btn('取消', '取消', null, () => $('modal').close()),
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
  const zone = btn(null, '选择上传文件', null, () => picker.click(), 'file-picker');
  zone.append(
    icon('upload'),
    el('b', {}, '点击选择或将文件拖到这里'),
    small('支持文档、图片、音频、视频，可批量上传'),
  );
  const names = el(
    'datalist',
    { id: 'destinations' },
    ...state.collections.map((c) => el('option', { value: c.name })),
  );
  const collection = el('input', {
    required: true,
    placeholder: '输入新名称或选择已有知识库',
    maxLength: 80,
    value: create
      ? ''
      : state.scope ||
        (state.collections.length > 1 ? '' : state.collections[0]?.name || '默认知识库'),
  });
  collection.setAttribute('list', 'destinations');
  const tags = el('input', { maxLength: 4096, placeholder: '如 产品、手册（以逗号分隔）' });
  const warning = div('danger');
  const report = div('upload-report');
  const submit = el('button', { type: 'submit', class: 'button primary' }, '上传并索引');
  const cancel = btn('取消', '取消', null, () => $('modal').close());
  function draw() {
    report.replaceChildren(
      ...files.map((f, i) =>
        div(
          'queue-item',
          el('span', { class: 'truncate' }, f.name),
          small(size(f.size)),
          btn(
            null,
            '移除 ' + f.name,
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
    submit.disabled = !files.length;
  }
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
    label('知识库', collection),
    names,
    create
      ? small('添加首份资料时，将自动创建该知识库。')
      : small('同一库内的同名资料按版本保存，请确认导入位置。'),
    zone,
    picker,
    report,
    label('标签（可选）', tags),
    warning,
    div('actions', cancel, submit),
  );
  form.onsubmit = async (e) => {
    e.preventDefault();
    if (state.uploading || !files.length) return;
    const target = collection.value.trim();
    if (!target || /[\\/\n\r]/.test(target)) {
      warning.textContent = '请输入不含路径分隔符的知识库名称。';
      return;
    }
    const controls = $('modal').querySelectorAll('input,button');
    controls.forEach((x) => (x.disabled = true));
    state.uploading = true;
    warning.textContent = '';
    const failed = [];
    let i = 0;
    const rows = [...report.children];
    for (const file of files) {
      submit.textContent = '索引中 ' + ++i + ' / ' + files.length;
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
        notify('已索引 ' + n + ' 份资料');
        return;
      }
    }
    state.uploading = false;
    controls.forEach((x) => (x.disabled = false));
    files = failed.map(([file]) => file);
    draw();
    warning.textContent = failed.map(([file, reason]) => file.name + ' · ' + reason).join('\n');
    submit.textContent = '重试未成功的文件';
  };
  draw();
  showModal(create ? '新建知识库' : '上传文件', form);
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
  searchJob?.abort();
  $('output').replaceChildren();
  $('searchView').classList.remove('active');
  $('submit').disabled = false;
}
function setMedia(file, related = null) {
  state.related = related;
  state.media = file;
  $('attachment').hidden = !file && !related;
  $('attachment').replaceChildren();
  if (file || related) {
    setAsk(false);
    $('attachment').append(
      icon('attach'),
      el(
        'span',
        { class: 'truncate' },
        file?.name || '相似片段 · ' + related.title + ' ' + where(related),
      ),
      btn(null, '移除查询文件', 'close', () => setMedia(null), 'icon'),
    );
  }
  $('media').value = '';
  $('modeControl').hidden = state.ask;
  $('mode').options[1].disabled = !!(file || related);
  if ((file || related) && $('mode').value === 'lexical') $('mode').value = 'hybrid';
  $('query').placeholder =
    file || related
      ? '可添加文字，补充想要查找的内容…'
      : state.ask
        ? '向知识库提问，查看有据可查的回答…'
        : '输入关键词，或拖入一张图片、一段音频或视频…';
}
function setAsk(ask) {
  state.ask = ask;
  $('find').setAttribute('aria-pressed', !ask);
  $('ask').setAttribute('aria-pressed', ask);
  $('attach').hidden = ask;
  if (ask) setMedia(null);
  $('modeControl').hidden = ask;
  $('query').placeholder = ask
    ? '向知识库提问，查看有据可查的回答…'
    : state.media || state.related
      ? '可添加文字，补充想要查找的内容…'
      : '输入关键词，或拖入一张图片、一段音频或视频…';
}
$('find').onclick = () => {
  setAsk(false);
  $('query').focus();
};
$('ask').onclick = () => {
  setAsk(true);
  $('query').focus();
};
$('attach').onclick = () => $('media').click();
$('media').onchange = () => setMedia($('media').files[0] || null);
droppable($('search'), (files) => {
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
async function submit(filter = '') {
  const query = $('query').value.trim();
  const { ask, media, related } = state;
  if (restricted()) {
    connect();
    return;
  }
  if (!query && !media && !related) {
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
  const args = { query, ...collArg(), limit: ask ? 6 : 20 };
  output.replaceChildren(
    div('placeholder', div('spin', icon('spin')), small(ask ? '正在核对证据…' : '正在检索…')),
  );
  try {
    let result;
    const req = { method: 'POST', signal: task.signal };
    if (ask) result = await api('/api/answer', { ...req, json: args });
    else if (media) {
      const fd = new FormData();
      for (const [k, v] of Object.entries(args)) fd.set(k, v);
      if (filter) fd.set('modalities', filter);
      fd.set('file', media);
      fd.set('mode', $('mode').value);
      result = await api('/api/search/media', { ...req, body: fd });
    } else {
      if (filter) args.modalities = [filter];
      if (related) args.evidence_id = related.id;
      result = await api('/api/search', { ...req, json: { ...args, mode: $('mode').value } });
    }
    if (task.signal.aborted) return;
    const hits = ask ? result.citations : result;
    output.replaceChildren();
    if (ask) {
      const text = el('p');
      for (const part of (result.answer || '').split(/(\[\d+\])/g)) {
        const ref = part.match(/^\[(\d+)\]$/);
        const hit = ref ? hits[Number(ref[1]) - 1] : null;
        text.append(hit ? btn(part, '查看引用 ' + part, null, () => details(hit), 'cite') : part);
      }
      output.append(
        div(
          'answer',
          el('h2', {}, icon('sparks'), result.grounded ? '根据资料回答' : '没有足够的证据'),
          text,
        ),
      );
    }
    const heading = div(
      'list-heading',
      el('h2', {}, (ask ? '引用来源' : '检索结果') + ' · ' + hits.length),
    );
    if (!ask) {
      const type = el(
        'select',
        { 'aria-label': '结果类型', onchange: (e) => submit(e.target.value) },
        ...Object.entries({ '': '全部类型', ...names }).map(([v, label]) =>
          el('option', { value: v, selected: filter === v }, label),
        ),
      );
      heading.append(type);
    }
    heading.append(btn('返回', '返回检索首页', 'close', home, 'button quiet'));
    output.append(heading);
    if (!hits.length) {
      if (!ask)
        output.append(
          div(
            'placeholder',
            icon('search'),
            el('b', {}, '没有匹配的片段'),
            small('试试其他关键词、文件类型或知识库。'),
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
      const b = btn(
        null,
        '查看证据 ' + hit.title + ' ' + where(hit),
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
      if (!ask && Number.isFinite(hit.score)) meta.append(small('得分 ' + hit.score.toFixed(3)));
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
  } catch (err) {
    if (!task.signal.aborted)
      output.replaceChildren(
        div('placeholder', small(errorText(err)), btn('重试', '重试', 'retry', run)),
      );
  } finally {
    if (!task.signal.aborted) $('submit').disabled = false;
  }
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
    if (!task.signal.aborted) button.textContent = '重试下载';
  } finally {
    button.disabled = false;
  }
}
async function playback(doc, media, task, message) {
  try {
    let src = fileUrl(doc);
    if (state.token) {
      message.textContent = '正在加载受限文件…';
      const res = await api(src, { signal: task.signal }, true);
      src = task.url(await res.blob());
    }
    media.onerror = () => {
      message.textContent = '此文件无法在浏览器预览，请下载原件。';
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
      box.append(el('h3', {}, evidence ? '关联片段' : '其他版本'));
      for (const item of others.slice(0, 12)) {
        const b = btn(
          null,
          evidence ? '查看关联片段' : '查看版本',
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
  const more = btn('加载更多片段', '加载更多片段', 'down', load, 'button outline more');
  const status = small('');
  body.append(el('h3', {}, '文件片段'), list, status, more);
  async function load() {
    more.disabled = true;
    status.textContent = '加载中…';
    try {
      const rows = await api('/api/documents/' + enc(doc.id) + '/segments?limit=20&offset=' + offset, {
        signal: task.signal,
      });
      if (task.signal.aborted) return;
      for (const hit of rows) {
        const b = btn(
          null,
          '查看片段 ' + (offset + 1) + ' ' + where(hit),
          null,
          () => details(hit),
          'related segment',
        );
        const note = where(hit) || '片段 ' + (offset + 1);
        b.append(
          el('b', {}, note),
          el('span', { class: 'truncate' }, hit.text || names[typeOf(hit)]),
          icon('right'),
        );
        list.append(b);
        offset++;
      }
      more.hidden = !rows.length || offset >= doc.segments;
      status.textContent = offset ? '' : '无可用片段';
    } catch (err) {
      if (task.signal.aborted) return;
      status.textContent = errorText(err);
      more.textContent = '重试';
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
  const title = dialogHeader(drawer, evidence ? '原始证据' : '文件详情');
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
          '从 ' + clock(doc.start) + ' 播放',
          '跳到命中位置',
          'time',
          () => {
            media.currentTime = doc.start;
            media.play().catch(() => {
              message.textContent = '请使用浏览器播放器查看。';
            });
          },
          'button outline',
        ),
      );
  }
  if (doc.text) body.append(el('h3', {}, '片段内容'), el('p', { class: 'excerpt' }, doc.text));
  const more = div('extras');
  for (const [key, name] of [
    ['ocr', '识别文字'],
    ['transcript', '转录'],
    ['caption', '描述'],
  ]) {
    const value = doc.meta?.[key];
    if (value && typeof value === 'string' && value !== doc.text)
      more.append(el('h3', {}, name), el('p', { class: 'excerpt' }, value));
  }
  const file = state.files.find((f) => f.id === (doc.document_id || doc.id));
  const tags = doc.tags || file?.tags || [];
  body.append(
    more,
    el('h3', {}, '文件信息'),
    fields([
      ['类型', names[typeOf(doc)]],
      ['来源', doc.source],
      ['标签', tags.join('、')],
      ['大小', file ? size(file.size) : null],
      ['添加时间', localDate(file?.created_at || doc.created_at)],
      ['片段数', file?.segments],
      [evidence ? '证据 ID' : '文件 ID', doc.id],
    ]),
  );
  const downloadButton = btn(
    '下载原件',
    '下载原件',
    'download',
    () => download(doc, task, downloadButton),
    'button outline',
  );
  const copy = btn(
    '复制引用',
    '复制引用',
    'copy',
    async () => {
      const ref = [doc.title, where(doc), doc.collection, 'v' + doc.version, doc.id]
        .filter(Boolean)
        .join(' · ');
      try {
        await navigator.clipboard.writeText(ref);
        copy.textContent = '已复制';
      } catch {
        body.append(el('textarea', { readOnly: true, value: ref }));
      }
    },
    'button outline',
  );
  const similar = btn(
    '找相似',
    '查找相似片段',
    'search',
    () => {
      drawer.close();
      if (state.view !== 'explore') changeView('explore');
      $('query').value = '';
      setMedia(null, doc);
      submit();
    },
    'button outline',
  );
  body.append(div('actions start', downloadButton, copy, evidence ? similar : null));
  if (!evidence) browseSegments(doc, body, task);
  const box = div('related-box');
  body.append(box);
  relatedList(doc, evidence, box, task);
}
refresh();
