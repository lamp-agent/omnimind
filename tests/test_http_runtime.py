"""Windows HTTP shutdown and default Uvicorn startup."""

import asyncio

import pytest

from omnimind import http_runtime


@pytest.mark.parametrize(
    "platform,version,use_selector",
    [
        ("linux", (3, 12, 10), False),
        ("darwin", (3, 14, 10), False),
        ("win32", (3, 11, 9), True),
        ("win32", (3, 12, 10), True),
        ("win32", (3, 13, 18), True),
        ("win32", (3, 14, 10), True),
        ("win32", (3, 14, 11), False),
        ("win32", (3, 15, 2), True),
        ("win32", (3, 15, 3), False),
        ("win32", (3, 16, 0), False),
    ],
)
def test_http_loop_choice(platform, version, use_selector):
    assert http_runtime._needs_selector(platform, version) is use_selector


def test_normal_uvicorn_run(monkeypatch):
    app = object()
    calls = []
    monkeypatch.setattr(http_runtime, "_needs_selector", lambda *args: False)
    monkeypatch.setattr(http_runtime.uvicorn, "run", lambda obj, **k: calls.append((obj, k)))
    http_runtime.run_server(app, host="127.0.0.1", port=8766)
    assert calls == [
        (app, dict(host="127.0.0.1", port=8766, proxy_headers=False, access_log=False))
    ]


@pytest.mark.parametrize("outcome", ["complete", "interrupted", "failed"])
def test_compatibility_runner_is_local_and_closes_on_exit(monkeypatch, outcome):
    app = object()
    loops = []

    class Probe:
        started = False

        def __init__(self, config):
            assert config.app is app
            assert config.host == "127.0.0.1" and config.port == 8765
            assert not config.access_log and not config.proxy_headers

        async def serve(self):
            loops.append(asyncio.get_running_loop())
            if outcome == "interrupted":
                raise KeyboardInterrupt
            self.started = outcome == "complete"

    monkeypatch.setattr(http_runtime, "_needs_selector", lambda *args: True)
    monkeypatch.setattr(http_runtime.uvicorn, "Server", Probe)
    with asyncio.Runner() as other:
        previous = other.get_loop()
        if outcome == "failed":
            with pytest.raises(RuntimeError, match="did not start"):
                http_runtime.run_server(app, host="127.0.0.1", port=8765)
        else:
            http_runtime.run_server(app, host="127.0.0.1", port=8765)
        assert isinstance(loops[0], asyncio.SelectorEventLoop)
        assert loops[0].is_closed() and not previous.is_closed()
        assert other.run(asyncio.sleep(0, result=True))
