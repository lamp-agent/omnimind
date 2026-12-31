'use strict';

// Timed text and tickets use indexed sources. Only explicit search submissions make these requests.
function createScopedSearch({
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
}) {
  function invalid(id, message) {
    notify(message);
    if (id.startsWith('ticket')) $('ticketOptions').open = true;
    $(id).focus();
    return null;
  }

  function quoteRequest(phrase, scope) {
    if (!scope) return null;
    const length = Array.from(phrase).length;
    if (
      length < 2 ||
      length > 160 ||
      /[\p{C}\p{Zl}\p{Zp}]/u.test(phrase) ||
      !/[\p{L}\p{N}]/u.test(phrase)
    )
      return invalid(
        'query',
        t('请输入 2 至 160 字的单行原话。', 'Enter a single phrase of 2–160 characters.'),
      );
    return {
      ...scope,
      phrase,
      channel: $('quoteChannel').value,
      ...($('quoteWords').checked ? { match: 'words' } : {}),
      limit: 10,
    };
  }

  function ticketRequest(question, scope) {
    if (!scope) return null;
    if (!question || Array.from(question).length > 1024)
      return invalid(
        'query',
        t('请输入工单问题，最多 1024 字。', 'Enter a ticket question of up to 1,024 characters.'),
      );
    const code = $('ticketCode').value.trim();
    const field = $('ticketField').value.trim();
    const expected = $('ticketExpected').value.trim();
    if (
      code &&
      (code.length < 2 || code.length > 64 || !/^[A-Za-z0-9]+(?:[._/-][A-Za-z0-9]+)*$/.test(code))
    )
      return invalid(
        'ticketCode',
        t('请检查编号，如 E17 或 SKU-209。', 'Check the code, e.g. E17 or SKU-209.'),
      );
    if (/[:：=]/.test(field))
      return invalid('ticketField', t('只需填入字段名。', 'Enter the field name alone.'));
    return {
      ...scope,
      question,
      ...(code ? { code } : {}),
      ...(field ? { field } : {}),
      ...(expected ? { expected } : {}),
    };
  }

  function timeString(value) {
    const millis = Math.round(value * 1000);
    const integer = Math.floor(millis / 1000);
    const parts = [Math.floor(integer / 60) % 60, integer % 60];
    if (integer >= 3600) parts.unshift(Math.floor(integer / 3600));
    const sub = millis % 1000;
    return (
      parts.map((n) => String(n).padStart(2, '0')).join(':') +
      (sub ? '.' + String(sub).padStart(3, '0') : '')
    );
  }

  function timeRange(hit) {
    return timeString(hit.start) + ' – ' + timeString(hit.end);
  }

  function validTiming(hit) {
    const precision =
      hit.channel === 'speech'
        ? ['word', 'utterance'].includes(hit.precision)
        : hit.channel === 'subtitle' && hit.precision === 'cue';
    return (
      precision &&
      hit.evidence_id &&
      hit.document_id &&
      typeof hit.quote === 'string' &&
      !!hit.quote.trim() &&
      Number.isFinite(hit.start) &&
      Number.isFinite(hit.end) &&
      0 <= hit.start &&
      hit.start < hit.end &&
      (['audio', 'video'].includes(hit.modality) ||
        (hit.modality === 'text' && hit.channel === 'subtitle'))
    );
  }

  function matchingWindow(hit, doc) {
    return (
      validTiming(hit) &&
      doc.is_current === true &&
      hit.evidence_id === doc.id &&
      hit.document_id === doc.document_id &&
      hit.collection === doc.collection &&
      hit.version === doc.version &&
      hit.modality === doc.modality &&
      Number.isFinite(doc.start) &&
      Number.isFinite(doc.end) &&
      hit.start >= doc.start &&
      hit.end <= doc.end
    );
  }
  function subtitleRanges(hit, doc) {
    if (doc.modality !== 'text' || doc.meta?.kind !== 'subtitle' || !matchingWindow(hit, doc))
      return [];
    const index = doc.text.indexOf(hit.quote);
    if (index < 0 || doc.text.indexOf(hit.quote, index + 1) !== -1) return [];
    const start = Array.from(doc.text.slice(0, index)).length;
    return [{ start, end: start + Array.from(hit.quote).length, quote: hit.quote }];
  }

  function quoteLabel(hit) {
    const labels = {
      word: t('语音转写 · 词级时间', 'Transcript · Word timing'),
      cue: t('字幕 · 整条时间', 'Subtitle · Cue timing'),
      utterance: t('语音转写 · 整句时间', 'Transcript · Utterance timing'),
    };
    const pause =
      hit.normalized === true
        ? /[,，]/.test(hit.quote)
          ? t(' · 原文有逗号停顿', ' · Comma in source')
          : t(' · 按词间逗号停顿匹配', ' · Comma rule applied')
        : '';
    return (
      labels[hit.precision] +
      pause +
      (hit.clipped ? t(' · 仅片段内部分', ' · Clipped to segment') : '')
    );
  }

  function quoteResults(request, { hits, truncated }) {
    const output = $('output');
    const valid = hits.filter(
      (hit) =>
        validTiming(hit) &&
        (request.match === 'words'
          ? typeof hit.normalized === 'boolean'
          : hit.normalized === undefined) &&
        (!request.collection || hit.collection === request.collection) &&
        (request.channel === 'any' || hit.channel === request.channel),
    );
    output.replaceChildren(
      div(
        'list-heading',
        el('h2', {}, t('逐字定位', 'Timed text matches')),
        small(t('显示 ' + count(valid.length) + ' 处', 'Showing ' + count(valid.length))),
      ),
    );
    if (valid.length !== hits.length)
      output.append(
        small(
          t(
            '有些结果与范围或时间不符，请重新查找。',
            'Some results have invalid sources or timings. Search again.',
          ),
        ),
      );
    if (truncated)
      output.append(
        small(
          t(
            '结果不完整，请用知识库、标签或更长的短语缩小范围。',
            'Partial results. Narrow by collection, tag or a longer phrase.',
          ),
        ),
      );
    if (!hits.length && !truncated) {
      output.append(
        div(
          'placeholder',
          small(
            t(
              '在已有转写或字幕里没有找到这句话，请检查措辞和查找范围。',
              'No matching timed text. Check the wording and source filter.',
            ),
          ),
        ),
      );
      return;
    }
    for (const hit of valid) {
      const play = hit.modality !== 'text';
      const label = play ? t('从此处播放', 'Play from match') : t('查看字幕', 'View subtitle');
      const when = timeRange(hit);
      const title = label + ' · ' + when + ' · ' + hit.title;
      const link = btn(
        div(
          'lookup-copy',
          el('b', {}, hit.title),
          small(hit.collection + ' · ' + quoteLabel(hit)),
          el('p', {}, hit.quote),
          el('strong', {}, when + ' · ' + label),
        ),
        title,
        play ? 'time' : 'right',
        () => details({ ...hit, id: hit.evidence_id }, true, [], play),
        'lookup-source timed-source',
      );
      output.append(link);
    }
  }

  function validTicket(request, result) {
    const { status, code, field, expected, answer, citations, missing_ids, required_tags } = result;
    if (!Array.isArray(required_tags) || !Array.isArray(citations) || !Array.isArray(missing_ids))
      return false;
    const selected = new Set([...citations.map((row) => row.evidence_id), ...missing_ids]);
    if (
      selected.size > 6 ||
      [...selected].some((id) => typeof id !== 'string' || !id) ||
      (request.field && field !== request.field) ||
      (request.expected || null) !== (expected || null) ||
      (request.required_tags || []).some((tag) => !required_tags.includes(tag)) ||
      (request.collection && citations.some((row) => row.collection !== request.collection))
    )
      return false;
    if (!selected.size) return status === 'insufficient' && !answer;
    if (
      !code ||
      (request.code && request.code.toLowerCase() !== code.toLowerCase()) ||
      !reviewMatchesSelection({ selected, expected }, result, code)
    )
      return false;
    if (status === 'insufficient' || status === 'conflict') return !answer;
    return typeof answer === 'string' && !!answer && citations.every((hit) => hit.value === answer);
  }

  function ticketResults(request, result) {
    const output = $('output');
    if (!validTicket(request, result)) {
      output.replaceChildren(
        div(
          'placeholder',
          small(
            t(
              '无法核对结果的编号和来源，请重新查询。',
              'Could not verify the code or sources. Search again.',
            ),
          ),
        ),
      );
      return;
    }
    const { status, reason, code, field, expected, required_tags, citations, missing_ids, answer } =
      result;
    const guidance = {
      no_code: t(
        '请在问题中写明一个编号，或展开上方选项指定编号。',
        'Include a code in the question or specify one above.',
      ),
      multiple_codes: t(
        '一次只核对一个编号，请保留一个编号再试。',
        'Check one code at a time. Remove any other codes.',
      ),
      missing_tags: t(
        '请补充型号和固件标签，例如 Model-X, v2。',
        'Include model and firmware tags, e.g. Model-X, v2.',
      ),
      ambiguous_tags: t(
        '请确认唯一的型号与固件版本，并填写原始标签。',
        'Specify one model and one firmware version using their exact tags.',
      ),
      unknown_field: t(
        '请展开上方选项，填写手册中的字段名。',
        'Specify the exact field name from the manual above.',
      ),
      no_match: t(
        '当前资料没有匹配的编号与标签。请检查型号、版本或知识库。',
        'No current match for this code and tags. Check the model, version or collection.',
      ),
      truncated: t(
        '匹配的片段过多。请用标签或知识库缩小范围，再核对全部结果。',
        'Too many matches. Narrow by tag or collection to check all results.',
      ),
      missing_field: t(
        '部分原文缺少明确对应的字段，请回看条目。',
        'Some entries lack a clear field value. Check the original text.',
      ),
      conflict: t(
        '多个处理记录给出了不同的值，请对照原文。',
        'The sources disagree. Check the original entries.',
      ),
    };
    const headings = {
      consistent: t('查到字段值', 'Field value found'),
      matched: t('符合预期值', 'Matches expected value'),
      mismatch: t('与预期值不符', 'Does not match expected value'),
      conflict: t('字段值有冲突', 'Conflicting values'),
      insufficient: t('证据不足', 'Insufficient evidence'),
    };
    const ok = ['consistent', 'matched'].includes(status);
    const panel = div(
      'lookup-outcome ticket-result',
      el('h2', { class: ok ? 'lookup-ok' : 'danger' }, headings[status]),
      small([code, ...required_tags].filter(Boolean).join(' · ')),
    );
    if (expected) panel.append(small(t('预期值 ', 'Expected value ') + expected));
    if (answer) panel.append(el('p', { class: 'ticket-answer' }, field + ' · ' + answer));
    if (Object.hasOwn(guidance, reason))
      panel.append(el('p', { class: 'ticket-guide' }, guidance[reason]));
    for (const hit of citations) panel.append(lookupSource(hit, hit.code + ' · ' + hit.value));
    for (const [i, eid] of missing_ids.entries()) {
      const label = t('查看未确认字段的片段 ', 'Check incomplete entry ') + (i + 1);
      panel.append(
        btn(label, label, 'right', () => details({ id: eid, evidence_id: eid }), 'version-open'),
      );
    }
    output.replaceChildren(panel);
  }

  return {
    quoteRequest,
    ticketRequest,
    timeRange,
    timeString,
    matchingWindow,
    subtitleRanges,
    quoteLabel,
    quoteResults,
    validTicket,
    ticketResults,
  };
}
