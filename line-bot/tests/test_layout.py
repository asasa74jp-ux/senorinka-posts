from bot.delivery import extract_reading
from bot.kantei import document_blocks
from bot.layout import phone_layout
from bot.notion import READING_HEADING

DOC = """A様、大変お待たせいたしました。
大切なお悩みをお聞かせくださり、ありがとうございます。

今回は安心できる言葉を並べるだけではなく、なぜ今お二人の流れが止まっているのか、そしてここからどこへ向かえるのかまで視えたままにお伝えしますね。

「一つ」
「二つ」
「三つ」

一文目です。二文目です。三文目です。「四文目。本当です」と書きました。

・本音
・時期
・すること
"""


def page_text(extra=()):
    blocks = document_blocks(phone_layout(DOC))
    for b in blocks:
        for r in b["paragraph"]["rich_text"]:
            r["plain_text"] = r["text"]["content"]
    blank = {"type": "paragraph", "paragraph": {"rich_text": []}}
    for at in extra:
        blocks.insert(at, blank)
    head = {"type": "heading_2", "heading_2": {"rich_text": [{"plain_text": READING_HEADING}]}}
    return extract_reading([head, blank, *blocks])


def test_layout_adds_only_line_breaks():
    out = phone_layout(DOC)
    assert "".join(out.split()) == "".join(DOC.split())
    assert "「一つ」\n「二つ」\n「三つ」" in out and "・本音\n・時期\n・すること" in out
    assert "「四文目。本当です」と" in out
    assert all(len(p.split("\n")) <= 6 for p in out.strip().split("\n\n"))


def test_layout_gathers_one_line_paragraphs():
    doc = "一。\n\n二。\n\n三。\n\n四。\n\nでは、なぜか。\n\n五。\n"
    assert phone_layout(doc) == "一。\n二。\n三。\n\n四。\n\nでは、なぜか。\n五。\n"


def test_blank_lines_reach_line():
    """見出しのすぐ下の空の行や、手で足した空の行があっても、段落の間の空行がLINEに届く。"""
    assert page_text() == phone_layout(DOC).strip()
    assert page_text(extra=[2]) == phone_layout(DOC).strip()
