"""Offline support example. The local catalog and its settings live only in a child process."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from contextlib import closing, contextmanager
from pathlib import Path


@contextmanager
def _workspace(prefix: str):
    keep = {"PATH", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "LANG", "LC_ALL"}
    env = {k: v for k, v in os.environ.items() if k.upper() in keep}
    with tempfile.TemporaryDirectory(prefix=prefix) as folder:
        env.update(
            TEMP=folder,
            TMP=folder,
            TMPDIR=folder,
            HOME=folder,
            USERPROFILE=folder,
            OMNIMIND_ENCODER="local",
            OMNIMIND_HOME=str(Path(folder) / "library"),
            OPENBLAS_NUM_THREADS="1",
            OMP_NUM_THREADS="1",
            MKL_NUM_THREADS="1",
        )
        yield folder, env


def run_demo() -> dict:
    """Build and remove a sample library without borrowing the caller's OmniMind settings."""
    # A fresh process isolates configuration without mutating os.environ in a running app.
    # Include this package root explicitly for both an installed wheel and a src checkout.
    package_root = Path(__file__).resolve().parents[1]
    child = (
        "import json, sys; sys.path.insert(0, sys.argv[1]); "
        "from omnimind.support_demo import _scenario; print(json.dumps(_scenario()))"
    )
    with _workspace("omnimind-demo-") as (folder, env):
        result = subprocess.run(
            [sys.executable, "-I", "-B", "-c", child, str(package_root)],
            cwd=folder,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            check=False,
        )
        if result.returncode:
            raise RuntimeError("The offline support example did not complete")
        return json.loads(result.stdout)


def _scenario() -> dict:
    from .core import KnowledgeBase
    from .evidence_review import LookupRequest, ReviewRequest, lookup, review_evidence
    from .types import Principal

    staff = Principal("support", frozenset({"manuals"}), subject="staff")
    editor = Principal("support", frozenset({"manuals", "internal"}), True, "editor")
    tags = ["Model-X", "v2"]
    field = "处理办法"

    with closing(KnowledgeBase(Path("library"))) as kb:

        def publish(name, action, *, code="E17", product="v2", collection="manuals"):
            source = Path(name + ".txt")
            source.write_text(f"故障码: {code}\n{field}: {action}\n", encoding="utf8")
            kb.ingest(editor, source, collection, title=name, tags=["Model-X", product])

        def find(who, code="E17", product="v2"):
            request = LookupRequest(code=code, required_tags=["Model-X", product])
            return lookup(kb, who, request)["hits"]

        def review(ids):
            request = ReviewRequest(
                evidence_ids=ids, required_tags=tags, code="E17", field=field, expected="打开帮助页"
            )
            return review_evidence(kb, staff, request)

        def check_current():
            report = review([h["evidence_id"] for h in find(staff)])
            return {
                "status": report["status"],
                "citations": [
                    {
                        k: c[k]
                        for k in (
                            "title",
                            "version",
                            "evidence_id",
                            "code",
                            "code_start",
                            "code_end",
                            "quote",
                            "quote_start",
                            "quote_end",
                        )
                    }
                    for c in report["citations"]
                ],
            }

        publish("用户手册", "打开帮助页")
        publish("客服速查表", "打开设置页")
        publish("其他故障码", "返回首页", code="E170")
        publish("新版手册", "打开诊断页", product="v3")
        publish("内部记录", "查看内部工单", collection="internal")
        before = check_current()
        old_id = next(c["evidence_id"] for c in before["citations"] if c["title"] == "客服速查表")
        publish("客服速查表", "打开帮助页")
        after = check_current()
        previous = kb.evidence(staff, old_id)
        try:
            review([old_id])
        except (KeyError, PermissionError):
            pass
        else:
            raise RuntimeError("A retired edition was accepted for a current check")

        visible = find(editor)
        internal_id = next(h["evidence_id"] for h in visible if h["collection"] == "internal")
        try:
            kb.evidence(staff, internal_id)
        except (KeyError, PermissionError):
            pass
        else:
            raise RuntimeError("Staff could read an internal note")

        return {
            "question": "Model-X v2 显示 E17，处理办法是打开帮助页吗？",
            "filters": {"code": "E17", "required_tags": tags},
            "before": before,
            "after": after,
            "history": {
                "evidence_id": previous["id"],
                "version": previous["version"],
                "is_current": previous["is_current"],
                "text": previous["text"],
                "accepted_for_current_review": False,
            },
            "controls": {
                "v2 / E170": [h["title"] for h in find(staff, code="E170")],
                "v3 / E17": [h["title"] for h in find(staff, product="v3")],
            },
            "access": {
                "staff_hits": len(find(staff)),
                "editor_hits": len(visible),
                "staff_can_read_internal": False,
            },
            "note": "本次演示仅使用临时资料。证据编号只在这次运行期间有效。",
        }
