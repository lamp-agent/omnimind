'use strict';

// Loaded before app.js. All reads go through the workspace's authenticated client and drawer job.
function createSourceTools({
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
}) {
  function citationId(value) {
    // Accept a single ID or the text made by Copy citation. Only the ID identifies the source.
    const match = value.trim().match(/^(?:.+ · v[1-9]\d* · )?([0-9a-f]{32})$/i);
    return match ? match[1].toLowerCase() : null;
  }

  function citationLink(serviceUrl, id) {
    // Use the desk's origin only. Neither account nor current page state belongs in a link.
    if (typeof id !== 'string' || !/^[0-9a-f]{32}$/i.test(id)) return null;
    try {
      const url = new URL(serviceUrl);
      if (!['http:', 'https:'].includes(url.protocol)) return null;
      return url.origin + '/#cite=' + id.toLowerCase();
    } catch {
      return null;
    }
  }

  function citationFromLink(value, serviceUrl) {
    // A pasted link is only a local ID. Do not request or navigate to the supplied URL.
    if (typeof value !== 'string') return null;
    const link = value.trim();
    const match = link.match(/#cite=([0-9a-fA-F]{32})$/);
    if (!match) return null;
    const canonical = citationLink(serviceUrl, match[1]);
    const id = match[1].toLowerCase();
    return canonical && link.slice(0, -32) + id === canonical ? id : null;
  }

  async function resolveCitation(id, signal) {
    // A file and a passage have the same ID format. Never retry a denial or a network error.
    let doc;
    try {
      doc = await api('/api/evidence/' + enc(id), { signal });
    } catch (error) {
      if (signal.aborted || error.status !== 404) throw error;
      doc = await api('/api/documents/' + enc(id), { signal });
    }
    if (doc?.id !== id)
      throw new Error(t('返回的编号与引用不符。', 'The returned ID does not match the citation.'));
    return doc;
  }

  function sourceRanges(record, doc, ranges) {
    if (!ranges.length || doc.id !== record.id || typeof doc.text !== 'string') return [];
    if (
      record.document_id !== doc.document_id ||
      record.collection !== doc.collection ||
      (record.version !== undefined && record.version !== doc.version)
    )
      return [];
    const text = Array.from(doc.text);
    const checked = [];
    for (const { start, end, quote } of ranges) {
      if (
        !Number.isSafeInteger(start) ||
        !Number.isSafeInteger(end) ||
        start < (checked.at(-1)?.end || 0) ||
        start >= end ||
        end > text.length
      )
        return [];
      const value = text.slice(start, end).join('');
      if (quote === undefined ? doc.text !== record.text : value !== quote) return [];
      checked.push({ start, end, quote: value });
    }
    return checked;
  }

  function validQuad(quad) {
    return (
      Array.isArray(quad) &&
      quad.length === 4 &&
      quad.every(
        (p) =>
          Array.isArray(p) && p.length === 2 && p.every((v) => Number.isFinite(v) && v >= 0 && v <= 1),
      ) &&
      quad.every(([x, y], i) => {
        const [a, b] = quad[(i + 3) % 4],
          [c, d] = quad[(i + 1) % 4];
        return (x - a) * (d - y) > (y - b) * (c - x);
      })
    );
  }

  function citationRange(part) {
    if (
      typeof part?.quote !== 'string' ||
      !part.quote.trim() ||
      !Number.isSafeInteger(part.quote_start) ||
      part.quote_start < 0 ||
      part.quote_end !== part.quote_start + Array.from(part.quote).length
    )
      return null;
    return { start: part.quote_start, end: part.quote_end, quote: part.quote };
  }

  // A field or a line can already include a scope value. Highlight it only once.
  function addScopeRanges(hit, ranges) {
    for (const key of [
      'model',
      'version',
      'code',
      'department',
      'effective_from',
      'effective_through',
      'expires_on',
    ]) {
      const range = citationRange(hit.scope?.[key] ?? hit.table?.scope?.[key]);
      if (range && ranges.every(({ start, end }) => range.end <= start || end <= range.start))
        ranges.push(range);
    }
  }

  // A table citation needs all three cells. The drawer rechecks the selected spans against the file.
  function tableHeader(hit) {
    const { header, code_quad, value_quad } = hit.table || {};
    if (
      hit.modality !== 'pdf' ||
      !hit.code ||
      !hit.value ||
      hit.value !== hit.quote ||
      ![header?.quad, code_quad, value_quad].every(validQuad)
    )
      return null;
    return citationRange(header);
  }

  // Regions use the same half-open Unicode offsets as the exact quote, including OCR.
  function checkedRegions(doc, range, response) {
    if (
      !response ||
      response.evidence_id !== doc.id ||
      response.document_id !== doc.document_id ||
      response.page !== doc.page ||
      response.version !== doc.version ||
      response.is_current !== doc.is_current
    )
      return { status: 'changed' };
    if (response.status !== 'located')
      return { status: response.status === 'ambiguous' ? 'ambiguous' : 'unavailable' };
    const regions = response.regions;
    if (!Array.isArray(regions) || !regions.length || regions.length > 128)
      return { status: 'unavailable' };
    const text = Array.from(range.quote);
    for (const row of regions) {
      if (
        !row ||
        !['native', 'ocr'].includes(row.source) ||
        !Number.isSafeInteger(row.quote_start) ||
        !Number.isSafeInteger(row.quote_end) ||
        row.quote_start < range.start ||
        row.quote_end > range.end ||
        row.quote_start >= row.quote_end ||
        text.slice(row.quote_start - range.start, row.quote_end - range.start).join('') !==
          row.quote ||
        !validQuad(row.quad)
      )
        return { status: 'unavailable' };
    }
    return { status: 'located', regions };
  }

  // The citation already carries the other cells' coordinates. Reuse them only
  // when each cell still agrees with a verified span in this exact page revision.
  function tableCells(record, doc, ranges) {
    if (
      !record?.table ||
      record.evidence_id !== doc.id ||
      !Number.isSafeInteger(doc.page) ||
      record.page !== doc.page ||
      record.document_id !== doc.document_id ||
      record.version !== doc.version ||
      !tableHeader(record)
    )
      return [];
    const table = record.table;
    const cells = [
      table.header,
      {
        quote: record.code,
        quote_start: record.code_start,
        quote_end: record.code_end,
        quad: table.code_quad,
      },
      { ...record, quad: table.value_quad },
    ];
    for (const key of ['model', 'version']) {
      const scope = record.scope?.[key] ?? table.scope?.[key];
      if (scope) cells.push(scope);
    }
    if (ranges.length !== cells.length) return [];
    const byOffset = new Map();
    for (const cell of cells) {
      const part = citationRange(cell);
      if (!part || !validQuad(cell.quad) || byOffset.has(part.start)) return [];
      byOffset.set(part.start, { ...part, quad: cell.quad });
    }
    const related = [];
    for (const { start, end, quote } of ranges) {
      const part = byOffset.get(start);
      if (!part || part.end !== end || part.quote !== quote) return [];
      related.push(part.quad);
      byOffset.delete(start);
    }
    return related;
  }

  function regionPreview(doc, ranges, task, record) {
    const cells = tableCells(record, doc, ranges);
    const img = el('img', { class: 'preview', alt: doc.title });
    const ns = 'http://www.w3.org/2000/svg';
    const overlay = document.createElementNS(ns, 'svg');
    overlay.setAttribute('class', 'source-masks');
    overlay.setAttribute('viewBox', '0 0 1000 1000');
    overlay.setAttribute('preserveAspectRatio', 'none');
    overlay.setAttribute('aria-hidden', 'true');
    const sheet = div('source-sheet', img, overlay);
    const viewport = el(
      'div',
      {
        class: 'source-scroll',
        role: 'region',
        tabIndex: 0,
        hidden: true,
        'aria-label': t('原件预览', 'Original preview'),
      },
      sheet,
    );
    const message = el(
      'span',
      { class: 'muted', role: 'status' },
      t('正在定位引文…', 'Locating passage…'),
    );
    const zoom = el(
      'button',
      {
        type: 'button',
        class: 'button quiet',
        hidden: true,
        'aria-label': t('放大预览', 'Zoom preview'),
        'aria-pressed': 'false',
        onclick: () => {
          const expanded = sheet.classList.toggle('expanded');
          zoom.setAttribute('aria-pressed', String(expanded));
          zoom.textContent = expanded ? t('适合宽度', 'Fit width') : t('放大', 'Zoom');
          center();
        },
      },
      t('放大', 'Zoom'),
    );
    const panel = el(
      'figure',
      { class: 'source-preview' },
      el('figcaption', {}, message, zoom),
      viewport,
    );
    let pending;
    let target;
    let failed = false;
    function center() {
      if (task.signal.aborted || viewport.hidden) return;
      let x = target ? target.x : 0.5;
      let y = target ? target.y : 0;
      if (target && cells.length) {
        // Keep the other cited cells visible when they fit at this zoom.
        const points = cells.flat();
        const xs = points.map(([a]) => a);
        const ys = points.map(([, b]) => b);
        if ((Math.max(...xs) - Math.min(...xs)) * sheet.clientWidth <= viewport.clientWidth - 16)
          x = (Math.max(...xs) + Math.min(...xs)) / 2;
        if ((Math.max(...ys) - Math.min(...ys)) * sheet.clientHeight <= viewport.clientHeight - 16)
          y = (Math.max(...ys) + Math.min(...ys)) / 2;
      }
      viewport.scrollLeft = x * sheet.clientWidth - viewport.clientWidth / 2;
      viewport.scrollTop = y * sheet.clientHeight - viewport.clientHeight / 2;
    }
    function unavailable() {
      failed = true;
      pending?.abort();
      viewport.hidden = zoom.hidden = true;
      message.textContent = t(
        '无法加载预览，请查看原文或下载原件。',
        'Preview unavailable. Read the text or download the original.',
      );
    }
    img.onload = () => {
      if (task.signal.aborted || failed) return;
      viewport.hidden = zoom.hidden = false;
      center();
    };
    img.onerror = unavailable;
    loadPreview(img, doc.id, task).then(() => {
      if (!task.signal.aborted && img.hidden) unavailable();
    });
    task.signal.addEventListener('abort', () => pending?.abort(), { once: true });

    async function select(index) {
      if (task.signal.aborted || failed) return;
      pending?.abort();
      overlay.replaceChildren();
      target = null;
      const range = ranges[index];
      const fallback = t(
        '此处没有可用的位置标记，请核对原文。',
        'No location available. Check the quoted text.',
      );
      if (!range || !range.quote.trim() || range.end - range.start > 512) {
        message.textContent = fallback;
        return;
      }
      const { signal } = (pending = new AbortController());
      message.textContent = t('正在定位引文…', 'Locating passage…');
      try {
        const result = await api('/api/evidence/' + enc(doc.id) + '/regions', {
          method: 'POST',
          signal,
          json: { quote: range.quote, quote_start: range.start, quote_end: range.end },
        });
        if (signal.aborted) return;
        const { status, regions } = checkedRegions(doc, range, result);
        if (status === 'changed') {
          message.textContent = t('资料已更新，请重新查看。', 'Source changed. Reopen this passage.');
          return;
        }
        if (status !== 'located') {
          message.textContent =
            status === 'ambiguous'
              ? t('有多个可能位置，请对照原文。', 'Several locations match. Check the original.')
              : fallback;
          return;
        }
        function mark(quad, secondary) {
          const polygon = document.createElementNS(ns, 'polygon');
          if (secondary) polygon.setAttribute('class', 'related-cell');
          polygon.setAttribute(
            'points',
            quad.map(([x, y]) => [x * 1000, y * 1000].join(',')).join(' '),
          );
          overlay.append(polygon);
        }
        const table = cells.length && regions.every((r) => r.source === 'native');
        if (table) {
          cells.forEach((quad, i) => {
            if (i !== index) mark(quad, true);
          });
        }
        for (const row of regions) mark(row.quad, false);
        const first = regions[0].quad;
        target = {
          x: first.reduce((sum, [x]) => sum + x, 0) / 4,
          y: first.reduce((sum, [, y]) => sum + y, 0) / 4,
        };
        center();
        if (table) {
          message.textContent = t(
            '橙色为当前引文，绿色为关联单元格。',
            'Orange marks the current quote. Green marks related cells.',
          );
          return;
        }
        message.textContent = regions.some((r) => r.source === 'ocr')
          ? t('识别文字按整行标记，请对照原图。', 'OCR highlights the whole line. Check the image.')
          : t('已标记当前引文。', 'Current passage highlighted.');
      } catch (err) {
        if (!signal.aborted) message.textContent = fallback;
      }
    }
    return { panel, select };
  }

  // Bound work to the two segments the reader is actually comparing.
  function revisionOrder(base, versions, otherId) {
    const peers = versions.filter(
      (row) => row.collection === base.collection && row.source === base.source,
    );
    const self = peers.find((row) => row.id === base.id);
    const other = peers.find((row) => row.id !== base.id && (!otherId || row.id === otherId));
    if (!self || !other || self.version === other.version) return [];
    return self.version < other.version ? [self, other] : [other, self];
  }

  function difference(a, b) {
    const oldText = Array.from(a),
      newText = Array.from(b);
    const n = Math.min(oldText.length, newText.length);
    let i = 0,
      tail = 0;
    while (i < n && oldText[i] === newText[i]) i++;
    while (i + tail < n && oldText.at(-1 - tail) === newText.at(-1 - tail)) tail++;
    const parts = (text) => [
      text.slice(0, i).join(''),
      text.slice(i, text.length - tail).join(''),
      text.slice(text.length - tail).join(''),
    ];
    return [parts(oldText), parts(newText)];
  }

  function versionComparison(holder, base, versions, task) {
    if (!revisionOrder(base, versions).length) return;
    const compareTo = el('select', {
      'aria-label': t('选择要对照的修订', 'Compare with revision'),
    });
    const versionLabel = (row) =>
      t('修订 ', 'Revision ') +
      row.version +
      ' · ' +
      localDate(row.created_at) +
      (row.retired_at ? '' : t(' · 当前', ' · Current'));
    for (const row of versions) {
      if (row.id === base.id || row.collection !== base.collection || row.source !== base.source)
        continue;
      compareTo.append(el('option', { value: row.id }, versionLabel(row)));
    }
    const panel = el('details', { class: 'versions' });
    const metadata = div('revision-meta');
    const sections = div('revision-columns');
    const feedback = el('p', { class: 'muted', role: 'status' });
    const ordinal = el('input', {
      type: 'number',
      min: 1,
      step: 1,
      value: 1,
      required: true,
      'aria-label': t('查看片段序号', 'Segment number'),
    });
    const total = small('');
    let index = 0,
      limit = 0,
      pair,
      pending;
    const previous = btn(
      null,
      t('上一段', 'Previous segment'),
      'right',
      () => load(index - 1),
      'icon previous',
    );
    const next = btn(null, t('下一段', 'Next segment'), 'right', () => load(index + 1), 'icon');
    const view = el(
      'form',
      {
        class: 'revision-step',
        onsubmit: (event) => {
          event.preventDefault();
          if (ordinal.checkValidity()) load(ordinal.valueAsNumber - 1);
        },
      },
      el('label', {}, t('片段', 'Segment'), ordinal),
      total,
      el('button', { type: 'submit', class: 'button quiet' }, t('查看', 'Go')),
      previous,
      next,
    );
    panel.append(
      el('summary', {}, t('对照修订记录', 'Compare revisions')),
      el('label', { class: 'revision-choose' }, t('对照版本', 'Compare with'), compareTo),
      metadata,
      view,
      feedback,
      sections,
    );
    holder.replaceChildren(panel);
    const cancel = () => pending?.abort();
    task.signal.addEventListener('abort', cancel, { once: true });

    function selectRevision() {
      pair = revisionOrder(base, versions, compareTo.value);
      if (!pair.length || !panel.open || task.signal.aborted) return;
      const [a, b] = pair;
      const notes = [];
      if (a.sha256 && b.sha256)
        notes.push(
          a.sha256 === b.sha256 ? t('原件相同', 'File unchanged') : t('原件有变化', 'File changed'),
        );
      if (a.title !== b.title) notes.push(t('标题有变化', 'Title changed'));
      if (a.segments !== b.segments)
        notes.push(t('片段数 ', 'Segments ') + count(a.segments) + ' → ' + count(b.segments));
      if (a.size !== b.size) notes.push(size(a.size) + ' → ' + size(b.size));
      metadata.replaceChildren(small(notes.join(' · ')));
      const added = b.tags.filter((tag) => !a.tags.includes(tag));
      const removed = a.tags.filter((tag) => !b.tags.includes(tag));
      if (added.length)
        metadata.append(small(t('新增标签 ', 'Tags added ') + added.join(t('、', ', '))));
      if (removed.length)
        metadata.append(small(t('移除标签 ', 'Tags removed ') + removed.join(t('、', ', '))));
      limit = Math.max(a.segments, b.segments);
      total.textContent = '/ ' + count(limit);
      ordinal.max = limit;
      load(0);
    }

    function column(row, hit, parts) {
      const block = div('revision-excerpt');
      const heading =
        row.id === base.id
          ? el('b', {}, versionLabel(row))
          : btn(
              versionLabel(row),
              t('打开此修订', 'Open this revision'),
              'right',
              () => details(row, false),
              'version-open',
            );
      block.append(heading);
      if (!hit) {
        block.append(small(t('此修订无对应序号。', 'No segment at this position.')));
        return block;
      }
      if (hit.text) {
        const [before, change, after] = parts;
        block.append(el('p', {}, before, change ? el('mark', {}, change) : null, after));
      } else block.append(small(t('此片段没有文字。', 'No text in this segment.')));
      const open = t('查看片段', 'Open segment');
      block.append(
        btn(open, open + ' · ' + versionLabel(row), 'right', () => details(hit), 'version-open'),
      );
      return block;
    }

    async function load(position) {
      if (
        !panel.open ||
        task.signal.aborted ||
        !Number.isInteger(position) ||
        position < 0 ||
        position >= limit
      )
        return;
      cancel();
      pending = new AbortController();
      const { signal } = pending;
      index = position;
      ordinal.value = index + 1;
      previous.disabled = !index;
      next.disabled = index + 1 >= limit;
      feedback.textContent = t('正在读取两份修订…', 'Loading revisions…');
      sections.replaceChildren();
      try {
        const [a, b] = await Promise.all(
          pair.map(async (row) => {
            if (position >= row.segments) return null;
            const results = await api(
              '/api/documents/' + enc(row.id) + '/segments?offset=' + position + '&limit=1',
              { signal },
            );
            const hit = results[0];
            if (
              !hit ||
              hit.document_id !== row.id ||
              hit.collection !== row.collection ||
              hit.version !== row.version ||
              hit.pos !== position ||
              hit.is_current !== !row.retired_at
            )
              throw new Error('Revision changed');
            return hit;
          }),
        );
        if (signal.aborted) return;
        const changed = difference(a?.text || '', b?.text || '');
        let message = t(
          '按序号对照。重新分段后，同一序号的内容可能不同。',
          'Compared by position. Segment boundaries may change.',
        );
        if (a?.text && b?.text && a.text === b.text)
          message = t('两个片段的文字一致。', 'Both segments have identical text.');
        else if (a?.text && b?.text)
          message = t(
            '按序号对照，标记从第一处到最后一处文字变化。',
            'Compared by position. Highlight spans the first through last text change.',
          );
        feedback.textContent = message;
        sections.replaceChildren(column(pair[0], a, changed[0]), column(pair[1], b, changed[1]));
      } catch {
        if (signal.aborted) return;
        sections.replaceChildren();
        feedback.textContent = t(
          '无法读取所选修订，请刷新文件列表。',
          'Cannot load these revisions. Refresh the file list.',
        );
      }
    }

    compareTo.onchange = selectRevision;
    panel.ontoggle = () => {
      if (panel.open) selectRevision();
      else {
        cancel();
        sections.replaceChildren();
      }
    };
  }

  return {
    citationId,
    citationLink,
    citationFromLink,
    resolveCitation,
    sourceRanges,
    addScopeRanges,
    tableHeader,
    tableCells,
    checkedRegions,
    regionPreview,
    revisionOrder,
    difference,
    versionComparison,
  };
}
