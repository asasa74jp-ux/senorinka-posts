"""鑑定書を、スマホの公式LINEで読みやすい改行にする（言葉は変えず、改行と空行だけ足す）。

・1文ごとに改行し、2文（または3行）ごとに空行を入れる
・長い文は、読点の位置で折る（「」や（）の中では折らない）
・「・」の箇条書きや、心の声の「」の並びは、まとまりのまま残す
"""

from __future__ import annotations

import re

LONG = 34      # これより長い行は、読点で折る（スマホで約2行分）
SHORT_SIDE = 8  # 折ったときに、これより短い切れ端は作らない
ENDS = ("。", "？", "！", "。」", "🌙")


def _sentences(line: str) -> list[str]:
    out, depth, start = [], 0, 0
    for i, ch in enumerate(line):
        depth += (ch in "「『（") - (ch in "」』）")
        if ch in "。？！" and depth <= 0 and line[i + 1:i + 2] not in ("。", "？", "！", "」", "』", "）", "🌙", ""):
            out.append(line[start:i + 1].strip())
            start = i + 1
    return [s for s in out + [line[start:].strip()] if s]


def _fold(sentence: str) -> list[str]:
    if len(sentence) <= LONG:
        return [sentence]
    depth, spots = 0, []
    for i, ch in enumerate(sentence):
        depth += (ch in "「『（") - (ch in "」』）")
        if ch == "、" and depth <= 0 and i + 1 >= SHORT_SIDE and len(sentence) - i - 1 >= SHORT_SIDE:
            spots.append(i + 1)
    if not spots:
        return [sentence]
    at = min(spots, key=lambda i: abs(i - len(sentence) / 2))
    return _fold(sentence[:at]) + _fold(sentence[at:])


def phone_layout(document: str) -> str:
    out = []
    for para in re.split(r"\n\s*\n", document.strip()):
        lines = [x.strip() for x in para.splitlines() if x.strip()]
        if any(x.startswith("・") for x in lines) or all(x.startswith("「") and x.endswith("」") for x in lines):
            out.append("\n".join(lines))
            continue
        group, count = [], 0
        for sentence in (s for line in lines for s in _sentences(line)):
            folded = _fold(sentence)
            if count and len(group) + len(folded) > 3:  # 長い文の前で一度区切る
                out.append("\n".join(group))
                group, count = [], 0
            group += folded
            if sentence.endswith(ENDS):
                count += 1
                if count == 2 or len(group) >= 3:
                    out.append("\n".join(group))
                    group, count = [], 0
        if group:
            out.append("\n".join(group))
    return "\n\n".join(out) + "\n"
