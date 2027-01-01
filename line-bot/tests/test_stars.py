from datetime import date, datetime, timezone

from bot.stars import SIGNS, longitudes, planet_signs


def test_known_positions():
    """2000年1月1日 12:00（世界時）の天文暦の値と合うか。"""
    lon = longitudes(datetime(2000, 1, 1, 12, tzinfo=timezone.utc))
    expected = {"太陽": ("やぎ座", 10.4), "月": ("さそり座", 13.3), "水星": ("やぎ座", 1.9),
                "金星": ("いて座", 1.6), "火星": ("みずがめ座", 28.0)}
    for star, (sign, degree) in expected.items():
        assert SIGNS[int(lon[star] // 30)] == sign
        assert abs(lon[star] % 30 - degree) < 0.3


def test_moon_without_time_is_marked_uncertain():
    signs = planet_signs(date(2000, 1, 3))
    assert all(0 < s["share"] <= 1 for s in signs.values())
    days = [planet_signs(date(2000, 1, d))["月"] for d in range(1, 29)]
    assert any(not m["certain"] for m in days) and any(m["certain"] for m in days)
