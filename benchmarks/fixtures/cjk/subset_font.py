"""Rebuild the embedded-font fixture. Install fonttools==4.69.1 for this step only."""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

CHARACTERS = "故障码处理办法级别颜色复位低蓝重启高红检查线缆绿其他组停止型号固件版本等待关闭"
INPUT_SHA256 = "a3041811a78c361b1de50f953c805e0244951c21c5bd412f7232ef0d899af0da"


def build(source: Path) -> None:
    from fontTools import subset
    from fontTools.ttLib import TTFont
    from fontTools.varLib.instancer import instantiateVariableFont

    if hashlib.sha256(source.read_bytes()).hexdigest() != INPUT_SHA256:
        raise ValueError("Unexpected font revision")
    font = TTFont(source, recalcTimestamp=False)
    options = subset.Options()
    options.layout_features = []
    options.name_IDs = [0, 1, 2, 3, 4, 5, 6, 13, 14]
    selected = subset.Subsetter(options=options)
    alphabet = {ord(ch) for ch in CHARACTERS} | set(range(32, 127))
    selected.populate(unicodes=alphabet)
    selected.subset(font)
    instantiateVariableFont(font, {"wght": 400}, inplace=True)
    if not alphabet <= set(font.getBestCmap()):
        raise ValueError("Fixture glyph missing")
    names = font["name"]
    family = "TableFixtureSC"
    for key, label in {
        1: family,
        2: "Regular",
        3: family + "-Regular",
        4: family + " Regular",
        6: family + "-Regular",
    }.items():
        names.removeNames(nameID=key)
        names.setName(label, key, 3, 1, 0x409)
    font.recalcTimestamp = False
    font.save(Path(__file__).with_name("TableFixtureSC.ttf"))


if __name__ == "__main__":
    build(Path(sys.argv[1]))
