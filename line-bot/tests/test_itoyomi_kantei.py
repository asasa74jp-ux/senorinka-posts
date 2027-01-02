from datetime import date

from bot import itoyomi_kantei as ito
from bot.kantei import KanteiWriter, summary_memo

TEMPLATE = """{{name}}様、お待たせいたしました。

【situation】
【empathy】
【kokoroatari】
【not_your_fault】

{{client_stars}}
【client_character】

{{partner_intro}}

{{partner_stars}}
【partner_character】

{{card_block}}
【honne】

【answer】

{{question_line}}

{{silence_block}}

【silence_reason】
【honest】
【future】

{{told}}をお伝えしました。

{{#CTA}}
【not_yet】
【paid_items】
【本鑑定希望】とお声がけください。
{{/CTA}}

【closing】
"""
RECIPE = {"itoyomi_template.txt": TEMPLATE, "itoyomi_prompt.txt": "{{client_materials}}\n{{partner_materials}}\n{{card}}",
          "itoyomi_example.txt": "見本", "star_materials.txt": "太陽｜みずがめ座｜頭で考えてから動く\n沈黙｜迷いの沈黙｜流れ",
          "free_reading_writing_rules.md": "", "client_voices.md": ""}


def values(partner="彼　1995年1月24日　生まれた時間はわからない", now="片思い", pain="返事が来ない",
           me="テスト　1990年1月1日　9時05分生まれ", result=""):
    return {"ご本人（お名前・生年月日）": me, "お相手様（お名前・生年月日）": partner, "現状とお相手様との関係": now,
            "今一番苦しいこと": pain, "本当はどうなりたいか・知りたいこと": "結婚したい", "糸よみの結果": result}


def answer(**over):
    base = {k: f"これは{k}の文です。" for k in ito.TEXT_FIELDS}
    base |= {"answer": "結論からお伝えすると、好意の芽が視えました。", "kokoroatari": ["一つ", "「二つ」", "三つ"], "paid_items": ["本音。", "・時期", "未来"],
             "contact_stopped": True, "review_reasons": [], "safety": "",
             "empathy": "\n".join(f"これは{i}番目の、ながさを合わせるための文です。" for i in range(75))}
    return base | over


def make(vals, **over):
    return ito.create(ito.build_input(vals), RECIPE, lambda system, problems, schema: answer(**over))


def test_birth_formats():
    b = ito.parse_birth("テスト　1990年1月1日　9時05分生まれ")
    assert (b["date"], b["hour"], b["minute"]) == (date(1990, 1, 1), 9, 5)
    assert ito.parse_birth("彼　（年はわからない）1月24日　生まれた時間はわからない")["date"] is None
    assert ito.parse_birth("彼")["month"] is None
    assert ito.age_of(date(2009, 1, 2), date(2027, 1, 1)) == 17


def test_document_has_stars_and_no_card():
    out = make(values())
    doc = out["document"]
    assert out["status"] == "合格", out["problems"]
    assert out["card"] is None and "カード" not in doc.split("ご感想")[0] and "これはhonneの文です。" in doc
    assert "テスト様は太陽がやぎ座、月がみずがめ座にある方です。" in doc
    assert "彼は太陽がみずがめ座、月はさそり座あたりにある方です。" in doc
    assert "彼の沈黙は「迷いの沈黙」です。" in doc and "なぜお返事は届かないのか" in doc
    assert "「一つ」\n「二つ」\n「三つ」" in doc and "・本音\n・時期\n・未来" in doc
    assert not any(c in doc for c in "━◆🌙🌌") and len(doc) <= 2501
    assert "なし（星から作成）" in summary_memo(out)


def test_card_without_partner_birth():
    out = make(values(partner="彼"))
    assert out["card"] and f"カードで視ると「{out['card']['name']}」" in out["document"]
    assert "の沈黙は「" not in out["document"]


def test_year_unknown_uses_sun_only():
    inp = ito.build_input(values(partner="彼　（年はわからない）1月24日"))
    assert inp["partner_stars"] == {"太陽": "みずがめ座"}


def test_contact_not_stopped_has_no_silence():
    doc = make(values(), contact_stopped=False)["document"]
    assert "の沈黙は「" not in doc and "なぜ言葉にしてくれないのか" in doc and "沈黙の理由" not in doc


def test_too_long_and_star_names_are_caught():
    out = make(values(), empathy="あ" * 3000, future="水星が動いています。")
    assert out["status"] == "未合格"
    assert any("2500字" in p for p in out["problems"]) and any("水星" in p for p in out["problems"])


def test_review_memo():
    out = make(values(now="複雑恋愛"))
    assert summary_memo(out).startswith("【要確認】複雑恋愛・既婚・不倫")
    assert make(values())["review"] == []


def test_minor_has_no_paid_guidance_and_adult_partner_stops():
    year = ito.now_jst().year - 16
    young = make(values(me=f"テスト　{year}年1月1日", partner="彼"))
    assert "本鑑定希望" not in young["document"] and any("18歳未満" in r for r in young["review"])
    adult = make(values(me=f"テスト　{year}年1月1日"))
    assert adult["status"] == "要確認" and "document" not in adult


def test_safety_makes_no_document():
    out = make(values(), safety="つらかったですね。")
    assert out["status"] == "要確認" and "document" not in out


def test_ongoing_relation_ignores_wish():
    assert ito.build_input(values())["relation"] == "止まっている恋"
    assert ito.build_input(values(now="夫婦"))["relation"] == "続いている関係"


def test_strip_headings_keeps_text():
    doc = "A様\n\n━━━━\n🌙 お気持ち\n━━━━\n\n本文\n\n◆ 引いたカード ◆\n『星』正位置\n\n文\n\n◆ 本鑑定では ◆\n・本音\nまで\n"
    assert ito.strip_headings(doc) == "A様\n\n本文\n\n文\n\n本鑑定では\n・本音\nまで\n"


def test_only_chosen_user_gets_new_style(monkeypatch):
    from bot import kantei

    class Recipe:
        def get(self, max_age=0):
            return {"old": "1"}

        def get_itoyomi(self, max_age=0):
            return RECIPE

    monkeypatch.setattr(kantei, "create_kanteisho", lambda inp, recipe, ask: {"old": True})
    w = KanteiWriter(None, recipe=Recipe(), ask=lambda s, p, schema=None: answer(), new_style=lambda u: u == "me")
    assert w._create(values(), "me")["style"] == "糸よみ版"
    assert w._create(values(), "other") == {"old": True}
    assert w._create(values(), "") == {"old": True}
