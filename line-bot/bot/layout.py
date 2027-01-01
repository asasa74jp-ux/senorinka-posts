"""鑑定書を、スマホの公式LINEで読みやすい改行にする（言葉は変えず、改行と空行だけ足す）。

1文ごとに空行を入れる。心の声の「」や「・」の箇条書きも、1つずつ離す。「」や（）の中では分けない。
"""

from __future__ import annotations

import re


def _sentences(line: str) -> list[str]:
    out, depth, start = [], 0, 0
    for i, ch in enumerate(line):
        depth += (ch in "「『（") - (ch in "」』）")
        if ch in "。？！" and depth <= 0 and line[i + 1:i + 2] not in ("。", "？", "！", "」", "』", "）", "🌙", ""):
            out.append(line[start:i + 1].strip())
            start = i + 1
    return [s for s in out + [line[start:].strip()] if s]


def phone_layout(document: str) -> str:
    out = []
    for line in document.splitlines():
        line = line.strip()
        if line.startswith("・"):
            out.append(line)
        elif line:
            out += _sentences(line)
    return "\n\n".join(out) + "\n"
