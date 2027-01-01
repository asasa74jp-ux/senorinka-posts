from datetime import date

from bot import aisho
from bot import kantei as k
from bot import itoyomi_kantei as ito


def birth(d, hour=None):
    return {"date": d, "hour": hour, "minute": 0}


def test_same_birthday_overlaps():
    keys = aisho.pair_keys(birth(date(1990, 1, 1), 9), birth(date(1990, 1, 1), 9))
    assert "月と月・重なる" in keys and "水星と水星・重なる" in keys


def test_no_birth_year_no_pair():
    assert aisho.pair_keys(birth(None), birth(date(1990, 1, 1))) == []
    assert aisho.pair_material([], {}) == "なし"


def test_unknown_time_moon_is_not_overlap():
    assert "月と月・重なる" not in aisho.pair_keys(birth(date(1990, 1, 1)), birth(date(1990, 1, 1)))


def test_material_picks_first_registered_key():
    materials = ito.parse_materials("相性｜月と月・なじむ｜気持ちの波が合いやすい")
    assert aisho.pair_material(["金星と火星・刺激", "月と月・なじむ"], materials) == "気持ちの波が合いやすい"


def test_minor_gets_no_pair():
    inp = ito.build_input({"ご本人": "テスト　2012年1月1日", "お相手": "彼　2012年1月1日"})
    assert inp["pair_keys"] == []


def test_star_names_are_checked():
    assert k.check_star_names("金星の人") and not k.check_star_names("月の光と太陽")
