"""Exercise workspace citation URLs with the browser's real helpers, without a server."""

import shutil
import subprocess
from pathlib import Path

import pytest

SOURCE = Path(__file__).parents[1] / "src" / "omnimind" / "static" / "source-tools.js"


def run_node(script: str) -> None:
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is required for workspace checks")
    setup = """
        const assert = require('node:assert/strict');
        const {citationLink, citationFromLink, citationId} = createSourceTools({});
        const id = '0af7cde9'.repeat(4);
        const origin = 'https://library.example:8443';
        const service = origin + '/workspace?token=private&collection=personal#chat';
        const link = origin + '/#cite=' + id;
    """
    subprocess.run(
        [node, "-"],
        input="\n".join([SOURCE.read_text(encoding="utf8"), setup, script]),
        encoding="utf8",
        check=True,
        timeout=10,
    )


def test_citation_links_round_trip_only_the_origin_and_evidence_id():
    run_node(
        r"""
        assert.equal(citationLink(service, id.toUpperCase()), link);
        assert.equal(citationFromLink(' \n' + link + '\t ', service), id);
        assert.equal(citationFromLink(origin + '/#cite=' + id.toUpperCase(), service), id);
        for (const [base, expected] of [
          ['http://127.0.0.1:8765/', 'http://127.0.0.1:8765'],
          ['http://[::1]:8765/#cite=' + 'f'.repeat(32), 'http://[::1]:8765'],
          ['https://Library.Example:443/files?token=private', 'https://library.example'],
        ]) {
          const value = citationLink(base, id);
          assert.equal(value, expected + '/#cite=' + id);
          assert.equal(citationFromLink(value, base), id);
        }
        """
    )


def test_citation_links_require_http_service_and_one_bare_hex_id():
    run_node(
        r"""
        for (const bad of ['', 'not a URL', '/workspace', 'https://', 'file:///workspace',
                           'ftp://library.example', 'data:text/plain,workspace']) {
          assert.equal(citationLink(bad, id), null, bad);
          assert.equal(citationFromLink(link, bad), null, bad);
        }
        for (const bad of ['', id.slice(1), id + '0', 'z' + id.slice(1), id + ',' + id,
                           '手册 · 客服 · v3 · ' + id, id + '&token=private']) {
          assert.equal(citationLink(service, bad), null, bad);
          assert.equal(citationFromLink(origin + '/#cite=' + bad, service), null, bad);
        }
        """
    )


def test_pasted_link_requires_exact_origin_root_and_single_citation_fragment():
    run_node(
        r"""
        const suffix = '/#cite=' + id;
        for (const bad of [
          suffix, '#cite=' + id, '//library.example:8443' + suffix,
          'https://other.example:8443' + suffix, 'http://library.example:8443' + suffix,
          'https://library.example:8444' + suffix, 'https://library.example' + suffix,
          'https://reader@library.example:8443' + suffix,
          origin + '/files' + suffix, origin + '/?token=private#cite=' + id,
          origin + '/#document=' + id, link + '#cite=' + id,
          link + '&cite=' + id, link + '\n' + link,
        ]) assert.equal(citationFromLink(bad, service), null, bad);
        """
    )


def test_link_and_legacy_citation_formats_stay_distinct():
    run_node(
        r"""
        const line = '手册 · 第 2 页 · 客服 · v17 · ' + id;
        for (const value of [id, line]) {
          assert.equal(citationId(value), id);
          assert.equal(citationFromLink(value, service), null);
        }
        assert.equal(citationId(link), null);
        """
    )
