'use strict';

// Only explicit search submissions send these requests, all against indexed sources.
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

  function validCode(code) {
    return code.length >= 2 && code.length <= 64 && /^[A-Za-z0-9]+(?:[._/-][A-Za-z0-9]+)*$/.test(code);
  }

  function resetQuotes(channel = 'any') {
    $('quoteChannel').value = channel;
    $('quoteVoice').value = '';
    $('quoteWords').checked = $('quoteHan').checked = false;
    $('quoteLiteral').checked = true;
  }

  function quoteMatch() {
    if ($('quoteHan').checked) return 'han';
    return $('quoteWords').checked ? 'words' : 'literal';
  }

  function quoteControls(enabled) {
    $('quoteOptions').hidden = !enabled;
    for (const id of ['quoteChannel', 'quoteLiteral', 'quoteHan', 'quoteWords'])
      $(id).disabled = !enabled;
    if (!enabled) resetQuotes();
    const hideVoice = !enabled || $('quoteChannel').value === 'speech';
    $('quoteVoiceControl').hidden = $('quoteVoice').disabled = hideVoice;
    if (hideVoice) $('quoteVoice').value = '';
    if (!enabled) return;
    const hint = $('quoteHint');
    const query = $('query');
    const match = quoteMatch();
    if (match === 'han') {
      query.placeholder = t('例如「打开设置」或「打開設置」…', 'Try “打开设置” or “打開設置”…');
      hint.textContent = t(
        '输入 4 至 160 个连续汉字。简繁转换可能有歧义，请核对原文。',
        'Use 4–160 consecutive Chinese characters. Check the original spelling for ambiguity.',
      );
    } else if (match === 'words') {
      query.placeholder = t('例如「check the inlet」…', 'Try “check the inlet”…');
      hint.textContent = t(
        '允许小写英文单词间有逗号，如“check, the inlet”。实际说法请回听原件。',
        'Allow commas between lowercase English words, e.g. “check, the inlet”. Listen to verify.',
      );
    } else {
      query.placeholder = t(
        '输入记得的原话，例如「下周三开始试运行」…',
        'Enter the exact words, e.g. “trial starts Wednesday”…',
      );
      hint.textContent = t(
        '输入 2 至 160 字的原话，保留标点。',
        'Enter 2–160 characters, including the original punctuation.',
      );
    }
  }

  function validVoice(voice) {
    // Count Unicode code points. ASCII space is the only printable separator.
    return (
      typeof voice === 'string' &&
      voice.length > 0 &&
      voice.trim() === voice &&
      Array.from(voice).length <= 80 &&
      !/[\p{C}\p{Z}]/u.test(voice.replace(/ /g, ''))
    );
  }

  function quoteRequest(phrase, scope) {
    if (!scope) return null;
    const match = quoteMatch();
    if (match === 'han' && !/^[\u3400-\u4dbf\u4e00-\u9fff]{4,160}$/u.test(phrase))
      return invalid(
        'query',
        t(
          '请输入 4 至 160 个连续汉字。含空格、数字或标点时，请选「原文匹配」。',
          'Use 4–160 consecutive Chinese characters. For spaces, digits or punctuation, use Literal.',
        ),
      );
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
    const channel = $('quoteChannel').value;
    const voice = channel === 'speech' ? '' : $('quoteVoice').value.trim();
    if (voice && !validVoice(voice))
      return invalid(
        'quoteVoice',
        t(
          '请填写 1 至 80 个可打印字符的字幕标注，或清空说话人。',
          'Use 1–80 printable characters for the WebVTT label, or clear the speaker filter.',
        ),
      );
    return {
      ...scope,
      phrase,
      channel,
      ...(voice ? { voice: voice.replace(/ +/g, ' ') } : {}),
      ...(match === 'literal' ? {} : { match }),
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
    if (code && !validCode(code))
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

  // Keep policy dates as calendar days. Never infer a date from a local clock or a file upload.
  function calendarDay(value) {
    if (typeof value !== 'string' || !/^(?!0000)\d{4}-\d{2}-\d{2}$/.test(value)) return false;
    const date = new Date(value + 'T00:00:00Z');
    return Number.isFinite(+date) && date.toISOString().slice(0, 10) === value;
  }

  function policyRequest({ collection }) {
    const code = $('policyCode').value.trim();
    const department = $('policyDepartment').value.trim();
    const on = $('policyOn').value;
    const field = $('policyField').value.trim();
    if (!validCode(code))
      return invalid(
        'policyCode',
        t('请输入完整的制度编号，如 TR-7。', 'Enter the full policy ID, e.g. TR-7.'),
      );
    if (!department || Array.from(department).length > 80)
      return invalid(
        'policyDepartment',
        t('请填写适用部门，最多 80 字。', 'Enter a department of up to 80 characters.'),
      );
    if (!calendarDay(on))
      return invalid('policyOn', t('请选择业务发生的日期。', 'Choose the date of the event.'));
    if (!field || Array.from(field).length > 64 || /[:：=＝]/.test(field))
      return invalid(
        'policyField',
        t('请填原文中的字段名，最多 64 字。', 'Enter the exact field name, up to 64 characters.'),
      );
    return { code, department, on, field, ...(collection ? { collection } : {}) };
  }

  function timeString(value, compact = false) {
    const millis = Math.round(value * 1000);
    const integer = Math.floor(millis / 1000);
    const parts = [Math.floor(integer / 60) % 60, integer % 60];
    if (integer >= 3600) parts.unshift(Math.floor(integer / 3600));
    const sub = millis % 1000;
    const fraction = String(sub).padStart(3, '0');
    return (
      parts.map((n) => String(n).padStart(2, '0')).join(':') +
      (sub ? '.' + (compact ? fraction.replace(/0+$/, '') : fraction) : '')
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
      (hit.voice === undefined || (hit.channel === 'subtitle' && validVoice(hit.voice))) &&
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

  function matchingVoice(hit, doc) {
    if (!hit.voice) return true;
    if (doc.modality === 'text')
      return (
        doc.meta?.kind === 'subtitle' &&
        doc.meta.voice === hit.voice &&
        typeof doc.text === 'string' &&
        doc.text.includes(hit.quote)
      );
    // One video segment can contain several speakers, even for the same time range.
    return (
      Array.isArray(doc.meta?.subtitles) &&
      doc.meta.subtitles.some(
        (cue) =>
          cue?.voice === hit.voice &&
          typeof cue.text === 'string' &&
          cue.text.includes(hit.quote) &&
          Math.max(doc.start, cue.start) === hit.start &&
          Math.min(doc.end, cue.end) === hit.end,
      )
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
      hit.end <= doc.end &&
      matchingVoice(hit, doc)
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
    let rule = '';
    if (hit.normalized === true && hit.quoteMatch === 'han')
      rule = t(' · 简繁匹配', ' · Simplified/traditional match');
    if (hit.normalized === true && hit.quoteMatch === 'words')
      rule = /[,，]/.test(hit.quote)
        ? t(' · 原文有逗号停顿', ' · Comma in source')
        : t(' · 按词间逗号停顿匹配', ' · Comma rule applied');
    return (
      labels[hit.precision] +
      rule +
      (hit.clipped ? t(' · 仅片段内部分', ' · Clipped to segment') : '')
    );
  }

  function voiceBadge(voice) {
    if (!validVoice(voice)) return null;
    return el(
      'span',
      { class: 'timed-voice' },
      t('字幕标注 · ', 'WebVTT label · '),
      el('bdi', {}, voice),
    );
  }

  function noQuoteMessage(request) {
    if (request.voice)
      return t(
        '没有找到匹配的字幕。请核对说话人标注和大小写，或清空说话人再查。',
        'No matching subtitles. Check the label and its case, or clear the speaker filter.',
      );
    if (request.match === 'han')
      return t(
        '没有找到这句话。请换一组连续汉字，或选「原文匹配」查含标点的原话。',
        'No match. Try another Chinese phrase or use Literal to include punctuation.',
      );
    return t(
      '在已有转写或字幕里没有找到这句话，请检查措辞和查找范围。',
      'No matching timed text. Check the wording and source filter.',
    );
  }

  function quoteResults(request, { hits, truncated }) {
    const output = $('output');
    const valid = hits.filter(
      (hit) =>
        validTiming(hit) &&
        (request.match === 'words' || request.match === 'han'
          ? typeof hit.normalized === 'boolean'
          : hit.normalized === undefined) &&
        (!request.collection || hit.collection === request.collection) &&
        (!request.voice || hit.voice === request.voice) &&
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
      output.append(div('placeholder', small(noQuoteMessage(request))));
      return;
    }
    for (const result of valid) {
      // Keep the submitted rule with this result when opening the original in the drawer.
      const hit = request.match ? { ...result, quoteMatch: request.match } : result;
      const play = hit.modality !== 'text';
      const label = play ? t('从此处播放', 'Play from match') : t('查看字幕', 'View subtitle');
      const when = timeRange(hit);
      const source = hit.collection + ' · ' + quoteLabel(hit);
      const speaker = hit.voice && t('字幕标注 ', 'WebVTT label ') + hit.voice;
      const title = [label, when, hit.title, source, speaker, hit.quote].filter(Boolean).join(' · ');
      const link = btn(
        div(
          'lookup-copy',
          el('b', {}, hit.title),
          small(source),
          voiceBadge(hit.voice),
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
      historical_request: t(
        '工单只核对当前手册。要查旧版，请按 Alt+O 打开当时的引用。',
        'Tickets check current manuals. Press Alt+O to open a citation from the earlier revision.',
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

  // The server decides applicability. Display the cited boundary without converting dates to local time.
  function policyPeriod(scope) {
    const label = t('生效日期 ', 'Effective from ') + scope.effective_from.value + ' · ';
    if (scope.expires_on)
      return (
        label +
        t('失效日期 ', 'Expires on ') +
        scope.expires_on.value +
        t('（不含当天）', ' (exclusive)')
      );
    const through = scope.effective_through.value;
    if (through === '长期有效' || through.toLowerCase() === 'open-ended')
      return label + t('长期有效', 'Open-ended');
    return label + t('有效期至 ', 'Effective through ') + through + t('（含当天）', ' (inclusive)');
  }

  function validPolicy(request, result) {
    const { status, reason, answer, citations, candidates = [] } = result;
    if (
      !Array.isArray(citations) ||
      !Array.isArray(candidates) ||
      Object.entries(request).some(([key, value]) => result[key] !== value)
    )
      return false;
    const sameSource = (hit, code) =>
      hit?.evidence_id &&
      hit.document_id &&
      (!request.collection || request.collection === hit.collection) &&
      typeof code === 'string' &&
      code.toLowerCase() === request.code.toLowerCase();
    if (
      !candidates.every((hit) => sameSource(hit, hit?.code)) ||
      !citations.every(
        (hit) =>
          sameSource(hit, hit?.scope?.code?.value) &&
          hit.modality === 'text' &&
          hit.scope.department?.value === request.department &&
          typeof hit.scope.effective_from?.value === 'string' &&
          typeof (hit.scope.effective_through?.value ?? hit.scope.expires_on?.value) === 'string' &&
          typeof hit.value === 'string' &&
          hit.value &&
          typeof hit.quote === 'string' &&
          hit.quote.includes(hit.value),
      )
    )
      return false;
    if (status === 'insufficient') return true;
    if (status !== reason || candidates.length) return false;
    if (status === 'consistent') return citations.length === 1 && citations[0].value === answer;
    return status === 'conflict' && citations.length > 1;
  }

  function policyResults(request, result) {
    const output = $('output');
    if (!validPolicy(request, result)) {
      output.replaceChildren(
        div(
          'placeholder',
          small(
            t(
              '引文与核对条件不符，请重新查询。',
              'The sources do not match the policy check. Search again.',
            ),
          ),
        ),
      );
      return;
    }
    const { status, reason, answer, citations, candidates = [] } = result;
    const ok = status === 'consistent';
    const conflict = status === 'conflict';
    const guidance = {
      conflict: t(
        '同一业务日期有不同的字段值，请逐条核实原文。',
        'The values disagree for this date. Compare the original records.',
      ),
      truncated: t(
        '匹配记录过多，请选择具体知识库后再查。',
        'Too many records. Choose a specific collection and try again.',
      ),
      invalid_record: t(
        '请核对 .txt 原文和字段格式。每份文件须能完整读作一个片段，可参考上方示例。',
        'Check the .txt format and field names above. Each file must fit in one segment.',
      ),
      not_applicable: t(
        '没有适用于该部门和业务日期的记录。',
        'No record applies to this department and event date.',
      ),
      ambiguous: t(
        '有多条适用记录，字段值相同。请核实当日应使用哪一条。',
        'Several applicable records have the same value. Verify which record to use.',
      ),
      not_found: t(
        '未找到对应制度，请核对编号和当前知识库。',
        'No matching policy. Check the policy ID and collection.',
      ),
    };
    const heading = ok
      ? t('当日适用的字段值', 'Value on the event date')
      : conflict
        ? t('制度条款有冲突', 'Conflicting policy records')
        : t('证据不足', 'Insufficient evidence');
    const panel = div(
      'lookup-outcome ticket-result policy-result',
      el('h2', { class: ok ? 'lookup-ok' : 'danger' }, heading),
      small(
        [
          request.code,
          request.department,
          t('业务日期 ', 'Event date ') + request.on,
          request.field,
        ].join(' · '),
      ),
    );
    if (ok) panel.append(el('p', { class: 'ticket-answer' }, answer));
    else if (Object.hasOwn(guidance, reason))
      panel.append(el('p', { class: 'ticket-guide' }, guidance[reason]));
    for (const hit of citations) panel.append(lookupSource(hit, policyPeriod(hit.scope)));
    if (status === 'insufficient' && candidates.length) {
      panel.append(
        small(t('含该编号的资料，供人工核查', 'Sources containing this ID for manual review')),
      );
      for (const hit of candidates) panel.append(lookupSource(hit, null, false));
    }
    output.replaceChildren(panel);
  }

  return {
    resetQuotes,
    quoteControls,
    quoteRequest,
    ticketRequest,
    policyRequest,
    policyResults,
    timeRange,
    timeString,
    matchingWindow,
    subtitleRanges,
    voiceBadge,
    quoteLabel,
    quoteResults,
    validTicket,
    ticketResults,
  };
}
