"""Run the single-process HTTP workspace without changing the global event loop policy."""

from __future__ import annotations

import asyncio
import sys

import uvicorn


def _needs_selector(platform, version):
    # CPython gh-163645: a reset during proactor shutdown could skip the server detach.
    # In that case Server.wait_closed() waited forever after a cancelled media request.
    return platform == "win32" and (version < (3, 14, 11) or (3, 15, 0) <= version < (3, 15, 3))


def run_server(app, *, host: str, port: int):
    options = dict(host=host, port=port, proxy_headers=False, access_log=False)
    if not _needs_selector(sys.platform, sys.version_info[:3]):
        uvicorn.run(app, **options)
        return

    # Use the public serve coroutine on all supported Uvicorn versions. The selector
    # is local to this HTTP server. Other loops (e.g. MCP subprocesses) are unaffected.
    server = uvicorn.Server(uvicorn.Config(app, **options))
    try:
        with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
            runner.run(server.serve())
    except KeyboardInterrupt:
        return
    if not server.started:
        raise RuntimeError("The workspace did not start")
