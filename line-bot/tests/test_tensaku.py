import re

from bot import itoyomi_kantei as ito
from bot import kantei as k
from bot import tensaku as t
from test_itoyomi_kantei import RECIPE as NEW, answer, values
from test_kantei import RECIPE as OLD, Resp, result

GUIDE = {"tensaku_prompt.txt": "{{route}}|{{form}}|{{client_materials}}|{{partner_materials}}|{{card}}|{{draft}}|{{problems}}|{{length}}",
         "tensaku_cases.txt": "例"}
MATERIALS = "太陽｜みずがめ座｜頭で考えてから動く\n金星｜さそり座｜一人を深く想う\n太陽｜やぎ座｜責任感が強い"
DIRECT = {"ご本人（お名前・生年月日）": "あさみ　19900101", "お相手様（お名前・生年月日）": "ゆう　19950124",
          "現状とお相手様との関係": "事実婚。子ども3人" + "い" * 300, "今一番苦しいこと": "籍が入っていない",
          "本当はどうなりたいか・知りたいこと": "夫婦になりたい"}


class Recipe:
    def get(self, max_age=0):
        return OLD

    def get_itoyomi(self, max_age=0):
        return {**OLD, **NEW, "star_materials.txt": MATERIALS}

    def get_tensaku(self, max_age=0):
        return GUIDE


def review(revised, **over):
    return {"scores": {c: "○" for c in t.CRITERIA} | {"feeling": "△"}, "good": "温かい冒頭", "points": ["共感を具体的にした"],
            "revised": revised, "verdict": "送信OK", "human_check": [], **over}


def run(vals, draft, edits, use=True, recipe=None):
    """edits は添削の返事を順番に並べたもの。"""
    calls, left = [], list(edits)

    def ask(system, problems, schema=None, message=""):
        if message != t.MESSAGE:
            return draft
        calls.append((system, list(problems)))
        item = left.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    w = k.KanteiWriter(None, recipe=recipe or Recipe(), ask=ask, new_style=lambda u: True, use_tensaku=lambda u: use)
    return w._create(vals, "me"), calls


def test_itoyomi_route_is_edited():
    fixed = answer(future="ふたりで並んで歩く午後が、また来るのでしょう。")
    out, calls = run(values(result="私：やぎ座／彼：みずがめ座"), answer(), [review(fixed)])
    assert "並んで歩く午後" in out["document"] and out["status"] == "合格" and out["tensaku"]["verdict"] == "送信OK"
    assert "並んで歩く午後" not in out["tensaku"]["before"] and "糸よみアプリ" in calls[0][0] and "糸よみ版の型" in calls[0][0]
    memo = k.summary_memo(out)
    assert "【添削済み】判定：送信OK" in memo and "奥の感情△" in memo


def test_direct_route_gets_both_stars_and_keeps_headings_off():
    fixed = {**result(), "cold_reading": "あさみ様は太陽がやぎ座にある方です。ゆうさんは太陽がみずがめ座の方なのでしょう。"}
    out, calls = run(DIRECT, result(), [review(fixed)])
    system = calls[0][0]
    assert "公式LINEの質問への回答|カード1枚の型" in system
    assert "太陽（やぎ座）：責任感が強い" in system and "太陽（みずがめ座）：頭で考えてから動く" in system
    assert out["tensaku"]["used"] and "━" not in out["document"] and out["document"].startswith("あさみ様、続いている関係")


def test_invented_things_are_sent_back_then_draft_is_kept():
    bad = {**result(), "future": "5年後も一緒にいます。「カップの3」のように、おひつじ座と火星が動きます。"}
    out, calls = run(DIRECT, result(), [review(bad), review(bad)])
    told = "\n".join(calls[1][1])
    assert "5年" in told and "カップの3" in told and "おひつじ座" in told and "火星" in told
    assert not out["tensaku"]["used"] and "5年後" not in out["document"] and out["status"] == "合格"
    assert "下書きのまま" in k.summary_memo(out)
    good, calls = run(DIRECT, result(), [review(bad), review({**result(), "advice": "子ども3人との毎日を大切に。"})])
    assert good["tensaku"]["used"] and len(calls) == 2


def test_failure_and_missing_guide_keep_draft():
    out, _ = run(values(), answer(), [RuntimeError("混雑")])
    assert out["document"] and "下書きのまま" in out["note"] and "tensaku" not in out

    class NoGuide(Recipe):
        def get_tensaku(self, max_age=0):
            raise RuntimeError("見つかりません")
    assert run(values(), answer(), [], recipe=NoGuide())[0]["document"]


def test_stop_setting_changes_nothing():
    on, calls = run(values(), answer(), [], use=False)
    assert calls == [] and "tensaku" not in on and on["status"] == "合格"


def test_safety_and_human_check_need_a_person():
    out, _ = run(values(), answer(), [review(answer(safety="つかれていらっしゃる様子"))])
    assert out["tensaku"]["verdict"] == "人の確認が必要" and not out["tensaku"]["used"] and out["document"]
    assert k.summary_memo(out).startswith("【要確認】命や安全")
    out, _ = run(values(), answer(), [review(answer(), human_check=["お相手に家庭がある可能性"])])
    assert out["tensaku"]["used"] and out["tensaku"]["verdict"] == "人の確認が必要" and "お相手に家庭がある可能性" in out["review"]


def test_minor_still_has_no_paid_guidance():
    year = ito.now_jst().year - 16
    out, _ = run(values(me=f"テスト　{year}年1月1日", partner="彼"), answer(), [review(answer())])
    assert "本鑑定希望" not in out["document"] and out["tensaku"]["verdict"] == "人の確認が必要"


def test_draft_is_kept_above_the_sent_heading():
    from bot.delivery import extract_reading
    from bot.notion import READING_HEADING

    def block(kind, text=""):
        return {"id": f"{kind}-{text[:3]}", "type": kind, kind: {"rich_text": [{"plain_text": text}] if text else []}}
    page = [block("heading_3", "質問"), block("divider"), block("heading_2", READING_HEADING), block("paragraph", "本文")]

    class Http:
        def patch(self, url, headers=None, json=None, timeout=None):
            self.sent = json
            return Resp()

    class Notion:
        http = Http()

        def _headers(self):
            return {}

    class R(Recipe):
        def _blocks(self, page_id):
            return page
    k.KanteiWriter(Notion(), recipe=R())._keep_draft("p", "下書きの文")
    assert Notion.http.sent["after"] == page[1]["id"]
    shown = [dict(b) for b in page]
    shown.insert(2, {"type": "toggle", "toggle": {"rich_text": [{"plain_text": "添削前の下書き（見比べる用）"}]}})
    assert extract_reading(shown).strip() == "本文"


def test_every_placeholder_is_known():
    """Notionの指示文で使う {{ }} が、すべてプログラムから渡されている。"""
    names = ["route", "form", "relation_type", "name", "partner", "consult", "pain", "wish", "card", "silence_name", "under_18",
             "client_materials", "partner_materials", "length", "problems", "field_rules", "writing_rules", "fb_rules", "cases",
             "voices", "document", "draft"]
    guide = {**GUIDE, "tensaku_prompt.txt": "\n".join("{{%s}}" % n for n in names)}

    class R(Recipe):
        def get_tensaku(self, max_age=0):
            return guide
    _, calls = run(DIRECT, result(), [review(result())], recipe=R())
    assert not re.search(r"\{\{\w+\}\}", calls[0][0])


def test_repeated_name_and_memo_words():
    bad = answer(client_character="テスト様は誠実な方です。", partner_character="彼は慎重な方です。")
    _, calls = run(values(), answer(), [review(bad), review(answer())])
    assert sum("始まっています" in p for p in calls[1][1]) == 2
    out, _ = run(values(), answer(review_reasons=["字数を確認してください", "既婚の可能性"]),
                 [review(answer(), points=["client_character と empathy を直した"])])
    memo = k.summary_memo(out)
    assert "相談者の性格 と 共感 を直した" in memo and "字数を確認" not in memo and "既婚の可能性" in memo


def test_style_notes_find_choppy_and_repeated_words():
    assert t.style_notes({"a": "彼は、手紙を、嬉しく受け取りました。"})
    assert t.style_notes({"a": "まだ、残されています。"})
    assert t.style_notes({"a": "Aではなく光です。Bではなく花です。Cではなく海です。"})
    assert t.style_notes({"a": "彼は手紙を嬉しく受け取ったと視えました。\nけれど、返す言葉に迷っています。"}) == []


def test_style_notes_ask_again_but_do_not_reject():
    plain = answer()
    bad = answer(honest=plain["honest"] + "\n彼は、今も、迷っています。")
    out, calls = run(values(), plain, [review(bad), review(plain)])
    assert len(calls) == 2 and any("読点" in p for p in calls[1][1]) and out["tensaku"]["used"]


def test_style_retry_failure_keeps_first_edit():
    good = answer()
    bad = answer(honest=good["honest"] + "\n彼は、今も、迷っています。")
    out, calls = run(values(), good, [review(bad), RuntimeError("混雑")])
    assert len(calls) == 2 and out["tensaku"]["used"] and "彼は、今も、" in out["document"]
    assert any("読み直してほしい所" in p for p in out["tensaku"]["points"])


def test_several_names_need_a_check():
    key = "ご本人（お名前・生年月日）"
    assert k.has_several_names({key: "まみ・はな・りく　1990年1月1日"})
    assert not k.has_several_names({key: "あさみ　19850704、女性"})
    assert not k.has_several_names({key: "山田 花子、1990年1月1日"})


def test_direct_route_draft_gets_star_materials():
    recipe = Recipe()
    recipe.get = lambda max_age=0: {**OLD, "prompt.txt": "材料:{{client_materials}}|{{partner_materials}}|{{pair_material}}"}
    seen = []

    def ask(system, problems, schema=None, message=""):
        seen.append(system)
        return result()

    k.KanteiWriter(None, recipe=recipe, ask=ask)._create(DIRECT, "me")
    assert "責任感が強い" in seen[0] and "頭で考えてから動く" in seen[0] and "{{" not in seen[0].split("\n")[0]
