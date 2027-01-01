"""生年月日から、太陽・月・水星・金星・火星の星座を出す（鑑定書の性格の材料用）。

「タロット鑑定書生成プログラム」の planet_signs.mjs と同じ計算。
精度のめやす：惑星は0.1度ほど、月は0.2度ほど。1900〜2050年の日本生まれ用。
"""

from __future__ import annotations

from collections import Counter
from datetime import date, datetime, timedelta, timezone
from math import atan2, cos, degrees, radians, sin, sqrt

SIGNS = ["おひつじ座", "おうし座", "ふたご座", "かに座", "しし座", "おとめ座",
         "てんびん座", "さそり座", "いて座", "やぎ座", "みずがめ座", "うお座"]
STARS = ["太陽", "月", "水星", "金星", "火星"]
MARGIN = {"太陽": 0.1, "月": 0.4, "水星": 0.3, "金星": 0.3, "火星": 0.3}  # 境目とみなす幅（度）
JST = timezone(timedelta(hours=9))
J2000 = datetime(2000, 1, 1, 12, tzinfo=timezone.utc)

# 惑星の軌道の数値（NASA JPL の概算用。1800〜2050年）
ORBITS = {
    "水星": [[0.38709927, 0.20563593, 7.00497902, 252.2503235, 77.45779628, 48.33076593],
             [0.00000037, 0.00001906, -0.00594749, 149472.67411175, 0.16047689, -0.12534081]],
    "金星": [[0.72333566, 0.00677672, 3.39467605, 181.9790995, 131.60246718, 76.67984255],
             [0.0000039, -0.00004107, -0.0007889, 58517.81538729, 0.00268329, -0.27769418]],
    "地球": [[1.00000261, 0.01671123, -0.00001531, 100.46457166, 102.93768193, 0],
             [0.00000562, -0.00004392, -0.01294668, 35999.37244981, 0.32327364, 0]],
    "火星": [[1.52371034, 0.0933941, 1.84969142, -4.55343205, -23.94362959, 49.55953891],
             [0.00001847, 0.00007882, -0.00813131, 19140.30268499, 0.44441088, -0.29257343]],
}


def _helio(planet: str, t: float) -> tuple[float, float]:
    a, e, inc, lon, peri, node = (v + d * t for v, d in zip(*ORBITS[planet]))
    m = (lon - peri + 180) % 360 - 180
    ea = m + degrees(e) * sin(radians(m))
    for _ in range(20):
        ea += (m - (ea - degrees(e) * sin(radians(ea)))) / (1 - e * cos(radians(ea)))
    x, y = a * (cos(radians(ea)) - e), a * sqrt(1 - e * e) * sin(radians(ea))
    o, n, i = radians(peri - node), radians(node), radians(inc)
    return ((cos(o) * cos(n) - sin(o) * sin(n) * cos(i)) * x + (-sin(o) * cos(n) - cos(o) * sin(n) * cos(i)) * y,
            (cos(o) * sin(n) + sin(o) * cos(n) * cos(i)) * x + (-sin(o) * sin(n) + cos(o) * cos(n) * cos(i)) * y)


def _moon(t: float) -> float:
    lon = 218.3164477 + 481267.88123421 * t
    d = radians(297.8501921 + 445267.1114034 * t)
    m = radians(357.5291092 + 35999.0502909 * t)
    n = radians(134.9633964 + 477198.8675055 * t)
    f = radians(93.272095 + 483202.0175233 * t)
    return (lon + 6.288774 * sin(n) + 1.274027 * sin(2 * d - n) + 0.658314 * sin(2 * d) + 0.213618 * sin(2 * n)
            - 0.185116 * sin(m) - 0.114332 * sin(2 * f) + 0.058793 * sin(2 * d - 2 * n)
            + 0.057066 * sin(2 * d - m - n) + 0.053322 * sin(2 * d + n) + 0.045758 * sin(2 * d - m)
            - 0.040923 * sin(m - n) - 0.03472 * sin(d) - 0.030383 * sin(m + n)) % 360


def longitudes(at: datetime) -> dict[str, float]:
    """その瞬間の、5つの星の黄経（度）。"""
    t = ((at - J2000).total_seconds() + 60) / 86400 / 36525
    prec = 1.396971 * t
    ex, ey = _helio("地球", t)
    out = {"太陽": (degrees(atan2(-ey, -ex)) + prec) % 360, "月": _moon(t)}
    for p in ("水星", "金星", "火星"):
        x, y = _helio(p, t)
        out[p] = (degrees(atan2(y - ey, x - ex)) + prec) % 360
    return out


def day_longitudes(born: date, hour: int | None = None, minute: int = 0) -> list[dict[str, float]]:
    """生まれた時刻の黄経。時間が分からないときは、その日の0時から24時までを30分ごとに。"""
    start = datetime(born.year, born.month, born.day, tzinfo=JST)
    if hour is not None:
        return [longitudes(start + timedelta(hours=hour, minutes=minute))]
    return [longitudes(start + timedelta(minutes=30 * i)) for i in range(49)]


def planet_signs(born: date, hour: int | None = None, minute: int = 0) -> dict[str, dict]:
    """{"太陽": {"sign": "みずがめ座", "share": 1.0, "certain": True}, ...}

    時間が分からないときは、その日の0時から24時までを30分ごとに見て、長くいる星座を採る。
    share はその星座にいる時間の割合。
    """
    samples = day_longitudes(born, hour, minute)
    result = {}
    for star in STARS:
        sign, count = Counter(SIGNS[int(s[star] // 30)] for s in samples).most_common(1)[0]
        edge = any(not MARGIN[star] <= s[star] % 30 <= 30 - MARGIN[star] for s in samples)
        result[star] = {"sign": sign, "share": count / len(samples),
                        "certain": count == len(samples) and not edge}
    return result
