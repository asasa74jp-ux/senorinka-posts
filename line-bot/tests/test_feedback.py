import logging

from bot.content import ContentStore
from bot.feedback import Feedback, body_of, is_feedback
from bot.records import MemoryRecords
from bot.router import Router
from conftest import test_tables as fresh_tables


def make(mode="全員", sent=True, owner="me"):
    tables = fresh_tables()
    rows = {r["項目"]: r for r in tables["設定"]}
    rows["感想のお礼カード"]["値"], rows["自分のLINEユーザーID"]["値"] = mode, owner
    rows["診断の受付"]["値"] = "受付中"

    class Src:
        def read_tables(self):
            return tables

    def reading_sent(uid):
        if isinstance(sent, Exception):
            raise sent
        return sent

    recs, told = MemoryRecords(), []
    r = Router(ContentStore(Src(), 300), records=recs, feedback=Feedback(recs, reading_sent, told.append))
    return r, recs, told


def send(r, text, user="u1", event=""):
    return [x.text for x in r.handle_text(user, text, name_of=lambda _: "🌹Ai🌹", event_id=event)]


def test_detect():
    assert all(is_feedback(t) for t in ["感想　よかった", " 「感想」当たってました", "【感想】x", "感想"])
    assert not is_feedback("鑑定の感想です")
    assert body_of("「感想」　掲載OK") == "" and body_of("感想:当たってた 掲載ＯＫ") == "当たってた"


def test_card_once_then_second_text():
    r, recs, told = make()
    first = send(r, "感想　当たっていました")[0]
    assert "お礼に、Ai様へカードを1枚" in first and "{" not in first
    assert recs.feedback[0]["掲載"] == "掲載不可" and recs.feedback[0]["カード"] in first
    assert "1回まで" in send(r, "感想　もう一度 掲載OK")[0]
    assert recs.feedback[1]["掲載"] == "掲載OK" and len(told) == 2
    assert "当たって" not in "".join(told)


def test_empty_then_card():
    r, recs, _ = make()
    assert "一言だけでも" in send(r, "感想")[0] and recs.feedback == []
    assert "カードを1枚" in send(r, "感想　ふつうでした")[0]


def test_harsh_feedback_gets_same_card():
    assert "カードを1枚" in send(make()[0], "感想　全然当たっていなくて残念")[0]


def test_stop_words_and_unsent_only_notify():
    for text, sent in [("感想　消えたいです", True), ("感想　返金してください", True), ("感想　よかった", False),
                       ("感想　よかった", RuntimeError("x"))]:
        r, recs, told = make(sent=sent)
        assert send(r, text) == [] and len(told) == 1 and recs.feedback[0]["カード"] == ""


def test_same_event_replies_once():
    r, recs, _ = make()
    assert send(r, "感想　よかった", event="e1") and send(r, "感想　よかった", event="e1") == []
    r.feedback._seen.clear()  # 再起動したあとでも
    assert send(r, "感想　よかった", event="e1") == [] and len(recs.feedback) == 1


def test_paid_request_is_notified():
    r, _, told = make()
    assert "カードを1枚" in send(r, "感想　よかった【本鑑定希望】")[0] and "本鑑定希望" in told[0]


def test_only_me_and_stop():
    r, recs, told = make(mode="自分だけ")
    assert send(r, "感想　よかった") == [] and recs.feedback == [] and told == []
    assert send(r, "感想　よかった", user="me")
    assert send(make(mode="停止")[0], "感想　よかった", user="me") == []
    assert send(make(mode="自分だけ", owner="")[0], "感想　よかった", user="") == []


def test_diagnosis_answer_is_not_taken():
    r, recs, _ = make()
    send(r, "診断")
    send(r, "感想を聞きたい")
    assert recs.feedback == [] and recs.get_session("u1").next_index == 1


def test_logs_have_no_content(caplog):
    with caplog.at_level(logging.DEBUG):
        send(make(sent=RuntimeError("x"))[0], "感想　ひみつの言葉")
    assert "ひみつ" not in caplog.text and "Ai" not in caplog.text


def test_tester_can_apply_again_others_cannot():
    r, recs, _ = make()
    for user in ("me", "u1"):
        for _ in range(2):
            send(r, "診断", user)
            for a in "abc":
                send(r, a, user)
    assert [x["ユーザーID"] for x in recs.receipts] == ["me", "me", "u1"]
