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
        assert.deepEqual(reviewRequest(lookup, check),
                         {...selection, field: '处理办法', expected: '按复位键'});
        check.expected = '';
        assert.deepEqual(reviewRequest(lookup, check), {...selection, field: '处理办法'});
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
        const a = {evidence_id: 'A', value: '复位', quote: '处理：复位', quote_start: 3, quote_end: 8};
        const b = {...a, evidence_id: 'B'};
        const valid = (status, citations, missing_ids = []) => reviewMatchesSelection(check,
          {status, citations, missing_ids, answer: '原图 [1] [2]'});
        assert(valid('consistent', [a, b]));
        assert(valid('conflict', [a, {...b, value: '暂停'}]));
        assert(valid('insufficient', [a], ['B']));
        assert(!valid('matched', [a], ['B']));
        assert(!valid('consistent', [a]));
        assert(!valid('conflict', [a, {evidence_id: 'C'}]));
        assert(!valid('observed', [a, b]));
        check.media = true;
        assert(valid('observed', [a, b]));
        assert(!valid('observed', [a], ['B']));
        assert(!valid('matched', [a, b]));
        let args;
        const details = (...input) => args = input;
        openLookupSource(a);
        assert.deepEqual(args, [{...a, id: 'A'}, true, [{start: 3, end: 8, quote: '处理：复位'}]]);
        openLookupSource({evidence_id: 'B', quote: ''});
        assert.deepEqual(args[2], []);
        """,
    )
