"""Check excerpts and inline citation buttons with the workspace's actual renderers."""

import shutil
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).parents[1] / "src" / "omnimind" / "static"


def run_ui(script: str) -> None:
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is required for workspace checks")
    app = (STATIC / "app.js").read_text(encoding="utf8")
    code = [(STATIC / "source-tools.js").read_text(encoding="utf8")]
    for name in ("verifiedRanges", "markedPassage", "answerCard"):
        start = app.index("function " + name + "(")
        code.append(app[start : app.index("\n}", start) + 2])
    code.append(
        """
        const assert = require('node:assert/strict');
        const el = (tag, props, ...children) => ({
          tag, ...props, children, append(...items) { this.children.push(...items) },
        });
        const div = (css, ...items) => el('div', {class:css}, ...items);
        const t = cn => cn, icon = String;
        const btn = (label, title, symbol, run, css) => el('button', {class:css, run}, label);
        const content = item => typeof item === 'string' ? item : item.children.map(content).join('');
        const marks = el => el.children.filter(item => item.tag === 'mark').map(content);
        """
    )
    subprocess.run(
        [node, "-"], input="\n".join([*code, script]), encoding="utf8", check=True, timeout=10
    )


def test_compact_answer_omits_other_records_but_drawer_keeps_exact_original_and_offsets():
    run_ui(
        r"""
        const fix = '处理办法：重启设备';
        const text = ['📖 E16', fix, 'E17', '处理办法：检查电源', 'E18', '指示灯熄灭',
                      fix, 'E19', '处理办法：联系厂家'].join('\n');
        const hit = {id:'page', document_id:'book', collection:'手册', version:4, text};
        function span(quote) {
          const start = Array.from(text.slice(0, text.lastIndexOf(quote))).length;
          return {citation:1, start, end:start + Array.from(quote).length, quote};
        }
        const [ranges] = verifiedRanges([hit], [
          span(fix), span('E18'), {...span('E19'), quote:'E18'}, {...span('E17'), citation:2}
        ]);
        const short = markedPassage(text, ranges, true);
        assert.deepEqual(marks(short), ['E18', fix]);
        assert.equal(content(short), 'E18 … ' + fix);

        const {sourceRanges} = createSourceTools({});
        const full = markedPassage(text, sourceRanges(hit, {...hit}, ranges));
        assert.equal(content(full), text);
        assert.deepEqual(marks(full), ['E18', fix]);
        assert.equal(full.children[0], text.slice(0, text.indexOf('E18')));
        assert.equal(full.children[2], '\n指示灯熄灭\n');
        """
    )


def test_only_appended_citations_open_sources_across_verbatim_and_media_answers():
    run_ui(
        r"""
        function check(answer, supports, expected, reviewing = false) {
          const citations = [{id:'v1'}, {id:'v2'}], opened = [];
          const card = answerCard({answer, supports, citations, grounded:true}, reviewing,
                                  (hit, index) => opened.push([hit.id, index]));
          const body = card.children.find(item => item.tag === 'p');
          assert.equal(content(body), answer);
          const buttons = body.children.filter(item => item.class === 'cite');
          assert.deepEqual(buttons.map(content), expected.map(n => '[' + n + ']'));
          buttons.forEach(button => button.run());
          assert.deepEqual(opened, expected.map(n => ['v' + n, n - 1]));
        }
        const line = '处理办法：按 [1] 键，再按 [2]';
        const supports = [1, 2].flatMap(citation => [
          {citation, quote:'E18'}, {citation, quote:line}
        ]);
        check(line + ' [1] [2]', supports, [1, 2]);
        const quote = '按 [1]\n再按 [2]';
        check(quote + ' [1]\n完成。 [1]', [{citation:1, quote}], [1, 1]);
        check('Two panels. [1][2]\nOne panel is blue. [2]', undefined, [1, 2, 2], true);
        check('See [1] on the keypad. [2]\nUnknown. [9]', [], [2]);
        """
    )
