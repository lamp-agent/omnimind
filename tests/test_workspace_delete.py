"""Exercise the workspace's delete dialog without a running server."""

import shutil
import subprocess
from pathlib import Path

import pytest

APP = Path(__file__).parents[1] / "src" / "omnimind" / "static" / "app.js"


@pytest.mark.parametrize("locale", ["zh", "en"])
def test_delete_requires_a_fresh_confirmation_after_a_revision_change(locale):
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is required for workspace checks")
    app = APP.read_text(encoding="utf8")
    start = app.index("function remove(doc)")
    remove = app[start : app.index("\n}", start) + 2]
    script = r"""
    const assert = require('node:assert/strict');
    const zh = process.argv[2] === 'zh', t = (cn, en) => zh ? cn : en;
    const old = {id:'a'.repeat(32), source:'gallery.txt', title:'Draft', collection:'Guides', version:1};
    const latest = {...old, id:'b'.repeat(32), title:'Published guide', version:2};
    const chat = {sources:[{document_id:old.id, source:old.source, collection:old.collection}]};
    const enc = encodeURIComponent, errorText = err => err.message;
    const calls = [], notices = [];
    let prompt, confirm, warning, status = 409, closed = 0, refreshed = 0, invalidated = 0;
    const api = async (path, options) => {
      calls.push([path, options.method, confirm.disabled]);
      if (status !== 204) throw Object.assign(new Error('Request failed'), {status});
    };
    const el = (tag, props, ...children) => {
      if (tag === 'button') {
        confirm = {...props, isConnected:true};
        return confirm;
      }
      return children.join('');
    };
    const div = (css, ...children) => {
      if (css === 'danger') {
        warning = {};
        return warning;
      }
      return children.join('');
    };
    const small = text => text, btn = () => '';
    const showModal = (title, body) => {prompt = body};
    const $ = id => ({close() {assert.equal(id, 'modal'); closed++; confirm.isConnected = false}});
    const notify = text => notices.push(text);
    const refresh = async () => {refreshed++};
    const invalidateChatScope = () => {invalidated++};
    const request = doc => ['/api/documents/' + doc.id + '?if_current=true', 'DELETE', true];
    (async () => {
      remove(old);
      assert.match(prompt, zh ? /当前版本 v1.*同一来源的全部历史版本/
                              : /current version \(v1\).*all previous versions of the same source/);
      for (const label of [old.source, old.title, old.collection]) assert.ok(prompt.includes(label));
      assert.equal(calls.length, 0);
      await confirm.onclick();
      assert.deepEqual(calls, [request(old)]);
      assert.equal(confirm.disabled, true);
      assert.deepEqual([closed, refreshed, invalidated], [1, 1, 0]);
      assert.match(notices[0], zh ? /未删除.*重新确认/ : /Nothing was deleted.*confirm again/);

      remove(latest);
      assert.ok(prompt.includes(latest.title) && prompt.includes('v2'));
      assert.equal(calls.length, 1);
      status = 500;
      await confirm.onclick();
      assert.equal(confirm.disabled, false);
      assert.equal(warning.textContent, 'Request failed');
      assert.deepEqual([closed, refreshed, invalidated], [1, 1, 0]);

      status = 204;
      await confirm.onclick();
      assert.deepEqual(calls, [request(old), request(latest), request(latest)]);
      assert.deepEqual([closed, refreshed, invalidated], [2, 2, 1]);
      assert.equal(notices[1], t('文件已删除', 'File deleted'));
    })().catch(err => {console.error(err); process.exitCode = 1});
    """
    subprocess.run(
        [node, "-", locale], input=remove + script, encoding="utf8", timeout=10, check=True
    )
