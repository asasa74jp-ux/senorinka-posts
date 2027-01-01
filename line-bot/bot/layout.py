"""鑑定書を、スマホの公式LINEで読みやすい改行にする（言葉は変えず、改行と空行だけ直す）。

2〜3行をひとまとまりにして、まとまりの間に空行を入れる。1行だけの段落が続くときは寄せる。
「」や（）の中では分けない。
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


def _chunks(lines: list[str]) -> list[list[str]]:
    """4行以上のまとまりは、2〜3行ずつに分ける（1行だけを余らせない）。箇条書きは分けない。"""
    if len(lines) <= 3 or any(x.startswith("・") for x in lines):
        return [lines]
    size = 2 if len(lines) == 4 else 3
    return [lines[:size]] + _chunks(lines[size:])


def phone_layout(document: str) -> str:
    paragraphs: list[list[str]] = []
    for block in re.split(r"\n\s*\n", document.strip()):
        lines = [s for line in block.splitlines() if line.strip() for s in _sentences(line.strip())]
        if lines:
            paragraphs.append(lines)

    merged: list[list[str]] = []
    short = False  # 直前のまとまりが、1行の段落を寄せたものか
    for lines in paragraphs:
        single = len(lines) == 1
        # 「では、〜のか。」は、話が切り替わるところなので前に寄せない
        if single and short and len(merged[-1]) < 3 and not lines[0].startswith("では、"):
            merged[-1] = merged[-1] + lines
            continue
        merged.append(lines)
        short = single
    return "\n\n".join("\n".join(c) for lines in merged for c in _chunks(lines)) + "\n"
