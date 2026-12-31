"""Run the workspace's code lookup and review helpers locally, without a browser or model."""

import shutil
import subprocess
from pathlib import Path

import pytest

APP = Path(__file__).parents[1] / "src" / "omnimind" / "static" / "app.js"


def run_js(*functions: str, assertions: str) -> None:
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is required to run workspace JavaScript")
    source = APP.read_text(encoding="utf8")
    # Load only the top-level helpers under test so startup cannot fetch the workspace.
    script = ["'use strict';", "const assert = require('node:assert/strict');"]
    for name in functions:
        start = source.index(f"function {name}(")
        script.append(source[start : source.index("\n}", start) + 2])
    script.append(assertions)
    subprocess.run([node, "-"], check=True, input="\n".join(script), encoding="utf8", timeout=10)


def test_lookup_and_review_scope():
    run_js(
        "scopedFilters",
        "lookupQuery",
        "reviewRequest",
        assertions="""
        const tags = {value: ' Model-X， v2、手册 ', focus() {}};
        const $ = id => id === 'lookupTags' ? tags : {focus() {}};
        const t = zh => zh, notify = () => {};
        const collArg = () => ({collection: '售后'});
        const lookup = lookupQuery('E17');
        const scope = {collection: '售后', required_tags: ['Model-X', 'v2', '手册']};
        assert.deepEqual(lookup, {...scope, code: 'E17', limit: 10});
        const check = {selected: new Set(['A', 'B']), field: ' 处理办法 ', expected: '按复位键 ',
                       question: '是什么颜色？'};
        const selection = {...scope, evidence_ids: ['A', 'B']};
        tags.value = '其他型号';
        assert.deepEqual(reviewRequest(lookup, check),
                         {...selection, code: 'E17', field: '处理办法', expected: '按复位键'});
        check.expected = '';
        assert.deepEqual(reviewRequest(lookup, check),
                         {...selection, code: 'E17', field: '处理办法'});
        assert.deepEqual(reviewRequest({code: 'SKU-3'}, check),
                         {evidence_ids: ['A', 'B'], code: 'SKU-3', field: '处理办法'});
        check.media = true;
        assert.deepEqual(reviewRequest(lookup, check), {...selection, question: '是什么颜色？'});
        tags.value = '';
        assert.equal(lookupQuery('A_1-X/2.3').required_tags, undefined);
        for (const code of ['A', 'E--17', '/E17', 'E17-', 'E17 错误', 'E'.repeat(65)])
          assert.equal(lookupQuery(code), null);
        for (const invalid of ['，', 'a,b,c,d,e,f,g,h,i', 'x,x', 'x,'.repeat(2), '字'.repeat(81)]) {
          tags.value = invalid;
          assert.equal(lookupQuery('E17'), null);
        }
        """,
    )


def test_review_requires_selected_sources_and_explicit_media_mode():
    run_js(
        "reviewMatchesSelection",
        "openLookupSource",
        assertions="""
        const check = {selected: new Set(['A', 'B'])};
        const a = {evidence_id: 'A', value: '复位', quote: '处理：复位', quote_start: 4, quote_end: 9,
                   code: 'e17', code_start: 0, code_end: 3};
        const b = {...a, evidence_id: 'B'};
        const valid = (status, citations, missing_ids = []) => reviewMatchesSelection(check,
          {status, citations, missing_ids, answer: '原图 [1] [2]'}, 'E17');
        assert(valid('consistent', [a, b]));
        assert(valid('conflict', [a, {...b, value: '暂停'}]));
        assert(!valid('conflict', [a,b]));
        assert(!valid('consistent', [a, {...b, value: '暂停'}]));
        check.expected=' 复位 ';
        assert(valid('matched', [a,b]));
        assert(!valid('mismatch', [a,b]));
        check.expected='暂停';
        assert(valid('mismatch', [a,b]));
        assert(!valid('matched', [a,b]));
        check.expected='';
        assert(valid('insufficient', [a], ['B']));
        assert(valid('insufficient', [], ['A', 'B']));
        for (const edit of [{code: 'E18'}, {code: undefined}, {code_start: -1}, {code_end: 5}]) {
          assert(!valid('matched', [a, {...b, ...edit}]));
          assert(!valid('insufficient', [{...b, ...edit}], ['A']));
        }
        assert(!valid('matched', [a], ['B']));
        assert(!valid('consistent', [a]));
        assert(!valid('conflict', [a, {evidence_id: 'C'}]));
        assert(!valid('observed', [a, b]));
        check.media = true;
        assert(valid('observed', [{evidence_id: 'A'}, {evidence_id: 'B'}]));
        assert(!valid('observed', [a], ['B']));
        assert(!valid('matched', [a, b]));
        let args;
        const details = (...input) => args = input;
        openLookupSource(a);
        assert.deepEqual(args, [{...a, id: 'A'}, true,
                                [{start: 0, end: 3, quote: 'e17'},
                                 {start: 4, end: 9, quote: '处理：复位'}]]);
        openLookupSource({...a, quote:'e17 处理：复位', quote_start:0});
        assert.deepEqual(args[2], [{start:0, end:9, quote:'e17 处理：复位'}]);
        openLookupSource({...a, code_start:10, code_end:13});
        assert.deepEqual(args[2].map(r => r.start), [4, 10]);
        openLookupSource({...a, match_source:'derived', quote:'e17 处理：复位', quote_start:0});
        assert.deepEqual(args[2], [{start:0, end:3, quote:'e17'}]);
        openLookupSource({evidence_id: 'B', quote: ''});
        assert.deepEqual(args[2], []);
        """,
    )
