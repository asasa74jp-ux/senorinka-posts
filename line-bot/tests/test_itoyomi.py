from bot.kantei import build_input
from bot.router import ITOYOMI_LABELS, clean_display_name, itoyomi_answers, parse_itoyomi, source_of
from test_diagnosis import make

APPLY = """【糸よみ鑑定のお申し込み】
■知ったきっかけ：Instagram
■あなたの生年月日：1982年12月4日　10時12分生まれ
■彼の生年月日：1988年1月23日　生まれた時間はわからない
■今のふたり：複雑恋愛
■今いちばんのお悩み：連絡が途切れて2か月。彼が今どう思っているのか知りたい
■なりたい未来：もう一度ゆっくり話せる関係に戻りたい
■【糸よみの結果】彼の沈黙：立ち止まりの沈黙／ふたりの糸：編みこむ糸／私：いて座／彼：みずがめ座／今のふたり：複雑恋愛"""


def test_parse_and_answers():
    fields = parse_itoyomi(APPLY)
    assert fields["知ったきっかけ"] == "Instagram"
    assert fields["糸よみの結果"].startswith("彼の沈黙：立ち止まりの沈黙")
    answers = itoyomi_answers(fields, "🌹Ai🌹")
    assert answers[:4] == ["Instagram", "Ai　1982年12月4日　10時12分生まれ",
                           "彼　1988年1月23日　生まれた時間はわからない", "複雑恋愛"]
    inp = build_input(dict(zip(ITOYOMI_LABELS, answers)))
    assert inp["name"] == "Ai" and inp["partner"] == "彼"
    assert (inp["partner_month"], inp["partner_day"]) == (1, 23)
    assert inp["silent"] is True  # 「連絡が途切れて」


def test_source_and_name():
    assert source_of("X（旧Twitter）の投稿") == "X"
    assert source_of("Xの記事") == "X"
    assert source_of("Threads") == "Threads"
    assert source_of("ココナラ") == "その他"
    assert clean_display_name("🌹Ai🌹") == "Ai"


def test_apply_registers_and_notifies():
    r, recs, _ = make()
    got = []
    r.on_receipt = lambda *a: got.append(a)
    replies = r.handle_text("u9", APPLY, name_of=lambda uid: "🌹Ai🌹")
    assert "受付番号 1番で承りました" in replies[0].text
    rec = recs.receipts[0]
    assert rec["項目"] == ITOYOMI_LABELS and rec["回答"][1].startswith("Ai　1982年")
    assert got and got[0][3] == ITOYOMI_LABELS
    # 2回目は受付済み
    again = r.handle_text("u9", APPLY, name_of=lambda uid: "Ai")
    assert "すでにお受けしています" in again[0].text and len(recs.receipts) == 1


def test_sample_is_not_registered():
    r, recs, _ = make()
    sample = "※これは見本です。上のフォームに…\n\n" + APPLY
    replies = r.handle_text("u1", sample)
    assert "見本のまま" in replies[0].text and not recs.receipts


def test_closed_switch():
    r, recs, _ = make({"診断の受付": "停止"})
    replies = r.handle_text("u1", APPLY)
    assert "お休み" in replies[0].text and not recs.receipts


def test_no_kare_san_in_document(monkeypatch):
    from bot import kantei
    monkeypatch.setattr(kantei, "run_checks", lambda *a: (10, [], []))
    monkeypatch.setattr(kantei, "build_document", lambda *a: "彼さんとの時間。彼氏さん")
    monkeypatch.setattr(kantei, "check_silence", lambda *a: [])
    recipe = {name: "x" for name in kantei.RECIPE_FILES}
    inp = {"name": "Ai", "partner": "彼", "consult": "c", "pain": "p", "wish": "w",
           "relation": "止まっている恋", "silent": False}
    out = kantei.create_kanteisho(inp, recipe, lambda *a: {})
    assert out["document"] == "彼との時間。彼氏さん"
