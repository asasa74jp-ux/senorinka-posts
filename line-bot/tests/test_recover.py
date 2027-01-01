from types import SimpleNamespace

from bot import recover as rec
from bot.notion import build_children
from bot.router import ITOYOMI_LABELS, ITOYOMI_QUESTIONS

ANSWERS = ["Instagram", "はな　1990年1月1日", "彼", "音信不通", "悩み", "願い", "彼の沈黙：立ち止まりの沈黙"]


class Writer:
    def __init__(self, blocks):
        self.recipe = SimpleNamespace(_blocks=lambda page_id: blocks)
        self.content = lambda: SimpleNamespace(questions=[])
        self.notion = None
        self.memos, self.written = [], []

    def _patch_page(self, page_id, status, memo):
        self.memos.append(memo)

    def write(self, page_id, values, user_id):
        self.written.append((page_id, values, user_id))


def page():
    return {"id": "p1", "properties": {"LINEユーザーID": {"rich_text": [{"plain_text": "U1"}]}}}


def test_stalled_page_is_rebuilt(monkeypatch):
    monkeypatch.setattr(rec, "stalled_pages", lambda notion: [page()])
    writer = Writer(build_children(ANSWERS, ITOYOMI_QUESTIONS))
    assert rec.recover(writer) == 1
    assert writer.memos == [rec.RETRYING]
    assert writer.written == [("p1", dict(zip(ITOYOMI_LABELS, ANSWERS)), "U1")]


def test_page_with_reading_is_not_written_twice(monkeypatch):
    monkeypatch.setattr(rec, "stalled_pages", lambda notion: [page()])
    blocks = build_children(ANSWERS, ITOYOMI_QUESTIONS)
    blocks.append({"type": "paragraph", "paragraph": {"rich_text": [{"text": {"content": "鑑定の本文"}}]}})
    writer = Writer(blocks)
    assert rec.recover(writer) == 0
    assert writer.memos == [rec.HAS_TEXT] and not writer.written


def test_unknown_question_is_left_for_a_person(monkeypatch):
    monkeypatch.setattr(rec, "stalled_pages", lambda notion: [page()])
    writer = Writer(build_children(["x"], ["今はもう無い質問"]))
    assert rec.recover(writer) == 0
    assert writer.memos == [rec.UNREADABLE]


def test_repeated_period_and_firm_silence_reason_are_noted():
    from bot.tensaku import style_notes

    notes = style_notes({"situation": "２か月です。2か月です。", "silence_reason": "彼は失礼だと感じて手が止まっています。2か月です。"})
    assert any("「2か月」3回" in n for n in notes) and any("沈黙の理由" in n for n in notes)
    assert not style_notes({"silence_reason": "こんな心の動きが考えられます。返事の形を探しています。"})
