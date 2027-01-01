"""お二人の星どうしの角度（相性）を計算して、鑑定書の材料を一つだけ選ぶ。

角度は、出生時間が分からない方はその日のどの時刻でも同じになるときだけ使う（あやふやな角度は書かない）。
ハウスやASC、時期の予測はしない。材料の文は star_materials.txt の「相性｜月と月・なじむ｜…」の行。
"""

from __future__ import annotations

from .stars import day_longitudes

# 角度、許す幅（度）、読み方
ASPECTS = [(0, 8, "重なる"), (60, 6, "なじむ"), (90, 8, "刺激"), (120, 8, "なじむ"), (180, 8, "刺激")]
# 恋愛で見る組み合わせ（上ほど優先）。どちらがご本人でも同じ名前にする
PAIRS = [("金星", "火星"), ("月", "月"), ("太陽", "月"), ("月", "金星"), ("金星", "金星"), ("水星", "水星")]


def pair_keys(me: dict, his: dict) -> list[str]:
    """当てはまる組み合わせを、角度がぴったりな順に返す。例：["月と月・なじむ", …]"""
    if not me.get("date") or not his.get("date"):
        return []
    mine = day_longitudes(me["date"], me["hour"], me["minute"])
    theirs = day_longitudes(his["date"], his["hour"], his["minute"])
    found = []
    for order, (a, b) in enumerate(PAIRS):
        for x, y in dict.fromkeys([(a, b), (b, a)]):
            gaps = [abs((s[x] - t[y] + 180) % 360 - 180) for s in mine for t in theirs]
            for angle, orb, tone in ASPECTS:
                worst = max(abs(g - angle) for g in gaps)
                if worst <= orb:
                    found.append((worst / orb, order, f"{a}と{b}・{tone}"))
    return list(dict.fromkeys(key for *_, key in sorted(found)))


def pair_material(keys: list[str], materials: dict) -> str:
    return next((materials[("相性", k)] for k in keys if ("相性", k) in materials), "なし")
