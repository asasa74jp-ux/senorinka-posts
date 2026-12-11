from bot import kantei as k

RECIPE = {
    "prompt.txt": "相談者名:{{name}} お相手:{{partner}} カード:{{card}}({{position}}) 関係:{{relation_type}}",
    "example.txt": "A様、お待たせいたしました。お手本の文章です。",
    "template.txt": "{{name}}様、止まっている恋の冒頭です。\n\n【situation】\n\n【kokoroatari 1行目】\n【kokoroatari 2行目】\n【kokoroatari 3行目】\n\n"
                    "{{partner}}のお気持ちを視たところ、「{{card}}」の{{position}}が出ています。\n【answer】\n\n{{silence}}\n\n{{CTA}}",
    "template_ongoing.txt": "{{name}}様、続いている関係の冒頭です。\n\n【situation】\n\n{{CTA}}",
    "cta.txt": "【cta_proposal】\n本鑑定をご希望の場合は、【本鑑定希望】とお声がけください。\n【encouragement】",
    "cta_ongoing.txt": "【cta_proposal】\n【encouragement】",
    "fb_rules.md": "fb", "free_reading_writing_rules.md": "rules", "client_voices.md": "voices",
}


def result(name="あさみ", body_len=1500):
    filler = "あ" * (body_len - 40)
    return {"situation": f"{name}様のお話です。", "empathy": filler, "kokoroatari": ["「スマホを見る」", "「待ってしまう」"],
            "not_your_fault": "本気だったからです。", "cold_reading": "優しい方なのでしょう。", "card_meaning": "このカードは休息を表します。",
            "answer": "結論からお伝えすると、想いは残っています。", "future": "道は残されています。", "cause": "大切なポイントです。",
            "advice": "毎日を大切に。", "encouragement": "消えるものではありません。",
            "cta_reading": "視させていただいた限りでは、迷いがあります。", "cta_proposal": "決して遠いものではないと思います。", "safety": ""}


def test_parse_answers():
    assert k.parse_name("あさみ　19850704、女") == "あさみ"
    assert k.parse_name("ゆうすけさん 1968/10/22 男性") == "ゆうすけ"
    assert k.parse_month_day("ゆう、19831022、男") == (10, 22)
    assert k.parse_month_day("1983年10月2日") == (10, 2)
    assert k.parse_month_day("不明") == (None, None)


def test_relation_and_silence_guess():
    assert k.guess_relation("付き合っている。お互いシングル") == "続いている関係"
    assert k.guess_relation("元彼と復縁したい") == "止まっている恋"
    assert k.guess_relation("事実婚、まだ彼が離婚できない") == "続いている関係"
    assert k.guess_silent("LINEが未読のまま3日") and not k.guess_silent("仲良くしたい")


def test_silence_type_from_birthday():
    assert k.silence_type_of(10, 22)["name"] == "迷いの沈黙"      # てんびん座
    assert k.silence_type_of(10, 24)["name"] == "殻の沈黙"        # さそり座
    assert k.silence_type_of(2, 30) is None


def test_build_input():
    inp = k.build_input({"流入元": "X", "ご本人（お名前・生年月日）": "あさみ　19850704、女",
                         "お相手様（お名前・生年月日）": "ゆう、19831022、男", "現状とお相手様との関係": "元彼。未読のまま",
                         "今一番苦しいこと": "連絡がない", "本当はどうなりたいか・知りたいこと": "復縁したい"})
    assert inp["name"] == "あさみ" and inp["partner"] == "ゆうさん"
    assert inp["relation"] == "止まっている恋" and inp["silent"] and (inp["partner_month"], inp["partner_day"]) == (10, 22)


def test_checks_find_problems():
    bad = result()
    bad["answer"] = "絶対に連絡が来ます。ゆり様"
    bad["kokoroatari"] = ["1つだけ"]
    n, problems, _ = k.run_checks(bad, "あさみ", "ゆうさん", "x", "y")
    text = "\n".join(problems)
    assert "絶対" in text and "ゆり様" in text and "kokoroatari" in text
    assert not k.run_checks(result(), "あさみ", "ゆうさん", "x", "y")[1]


def test_create_retries_then_builds_document():
    calls = []

    def ask(system, problems):
        calls.append(problems)
        return result(body_len=500) if len(calls) == 1 else result()

    inp = k.build_input({"ご本人": "あさみ 19850704", "お相手": "ゆう 19831022",
                         "現状": "元彼。未読のまま" + "い" * 300, "今一番": "つらい", "本当は": "復縁"})
    out = k.create_kanteisho(inp, RECIPE, ask, card={"name": "月", "position": "逆位置"})
    assert out["status"] == "合格" and len(calls) == 2 and "字です" in calls[1][0]
    doc = out["document"]
    assert doc.startswith("あさみ様、止まっている恋の冒頭です。")
    assert "ゆうさんのお気持ちを視たところ、「月」の逆位置が出ています。" in doc
    assert "ゆうさんの沈黙は「迷いの沈黙」" in doc          # 未読＋誕生日あり → 沈黙タイプの段落
    assert "【本鑑定希望】" in doc and "【situation】" not in doc and "{{" not in doc
    assert "\n\n\n" not in doc


def test_safety_stops_document():
    out = k.create_kanteisho(k.build_input({"ご本人": "a", "現状": "x"}), RECIPE,
                             lambda s, p: {**result(), "safety": "専門の窓口へ"})
    assert out["status"] == "要確認" and "document" not in out


def test_parse_recipe_joins_code_blocks():
    def h(t):
        return {"type": "heading_2", "heading_2": {"rich_text": [{"plain_text": t}]}}

    def code(t):
        return {"type": "code", "code": {"rich_text": [{"plain_text": t}]}}

    files = k.parse_recipe([{"type": "paragraph", "paragraph": {"rich_text": []}},
                            h("prompt.txt"), code("1行目"), code("2行目"), h("その他"), code("無視")])
    assert files == {"prompt.txt": "1行目\n2行目"}


class Resp:
    def __init__(self, d=None):
        self.d = d or {}

    def raise_for_status(self):
        pass

    def json(self):
        return self.d


class Http:
    def __init__(self):
        self.patches = []

    def patch(self, url, headers=None, json=None, timeout=None):
        self.patches.append((url, json))
        return Resp()


class Notion:
    def __init__(self):
        self.http = Http()

    def _headers(self):
        return {}


class Recipe:
    def get(self, max_age=None):
        return RECIPE


def test_writer_appends_reading_and_sets_status():
    n = Notion()
    w = k.KanteiWriter(n, recipe=Recipe(), ask=lambda s, p: result())
    out = w.write("page1", {"ご本人": "あさみ", "お相手": "ゆう", "現状": "付き合っている" + "い" * 300})
    assert out["status"] == "合格"
    appended = [j for u, j in n.http.patches if u.endswith("/children")]
    lines = [b["paragraph"]["rich_text"][0]["text"]["content"] if b["paragraph"]["rich_text"] else ""
             for b in appended[0]["children"]]
    assert lines[0] == "あさみ様、続いている関係の冒頭です。"
    props = [j for u, j in n.http.patches if u.endswith("/pages/page1")][0]["properties"]
    assert props["対応状況"]["status"]["name"] == "鑑定文作成中"
    assert "【自動作成】" in props["メモ"]["rich_text"][0]["text"]["content"]


def test_writer_failure_leaves_status_and_writes_memo():
    n = Notion()

    def boom(s, p):
        raise RuntimeError("鍵が違います")

    w = k.KanteiWriter(n, recipe=Recipe(), ask=boom)
    assert w.write("page1", {"ご本人": "a"})["status"] == "失敗"
    props = n.http.patches[-1][1]["properties"]
    assert "対応状況" not in props and "鍵が違います" in props["メモ"]["rich_text"][0]["text"]["content"]
