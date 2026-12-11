from bot.delivery import Delivery, extract_reading, split_messages
from bot.notion import READING_HEADING, build_children


def rt(text):
    return [{"plain_text": text}]


def para(text):
    return {"type": "paragraph", "paragraph": {"rich_text": rt(text)}}


HEAD = {"type": "heading_2", "heading_2": {"rich_text": rt(READING_HEADING)}}


def test_children_end_with_reading_heading():
    blocks = build_children(["a"], ["q"])
    assert blocks[-2]["heading_2"]["rich_text"][0]["text"]["content"] == READING_HEADING


def test_extract_only_below_heading():
    blocks = [para("回答（送らない）"), HEAD, para("あさみ様"), para(""), para("カードは月です🌙"),
              {"type": "bulleted_list_item", "bulleted_list_item": {"rich_text": rt("ポイント")}}]
    assert extract_reading(blocks) == "あさみ様\n\nカードは月です🌙\n・ポイント"
    assert extract_reading([para("x")]) is None


def test_paragraph_blocks_keep_breaks_and_split_bubbles():
    # 1段落＝1ブロック（段落の中は改行）の書き方
    blocks = [HEAD, para("あさみ様、お待たせしました。\nありがとうございます。"),
              para("「心当たり1」\n「心当たり2」"), para("今はご自身を大切に。"),
              para("今回の無料鑑定では、お気持ちをお伝えしました。"),
              {"type": "bulleted_list_item", "bulleted_list_item": {"rich_text": rt("本音")}},
              {"type": "bulleted_list_item", "bulleted_list_item": {"rich_text": rt("時期")}},
              para("向き合っていけますように。")]
    from bot.delivery import extract_bubbles
    assert extract_bubbles(blocks) == [
        "あさみ様、お待たせしました。\nありがとうございます。\n\n「心当たり1」\n「心当たり2」\n\n今はご自身を大切に。",
        "今回の無料鑑定では、お気持ちをお伝えしました。\n\n・本音\n・時期\n\n向き合っていけますように。",
    ]


def test_header_before_cta_goes_to_second_bubble():
    from bot.delivery import extract_bubbles
    blocks = [HEAD, para("本文"), para("━━━\n🌙 もう一歩深く視るなら\n━━━"), para("今回の無料鑑定では…")]
    assert extract_bubbles(blocks) == ["本文", "━━━\n🌙 もう一歩深く視るなら\n━━━\n\n今回の無料鑑定では…"]


def test_line_blocks_with_blank_blocks_and_divider():
    # 1行＝1ブロック、段落の間に空のブロック。区切り線で吹き出しを分ける
    from bot.delivery import extract_bubbles
    blocks = [HEAD, para("1行目"), para("2行目"), para(""), para("3行目"),
              {"type": "divider", "divider": {}}, para("案内"), para(""), para("おわり")]
    assert extract_bubbles(blocks) == ["1行目\n2行目\n\n3行目", "案内\n\nおわり"]


def test_send_two_bubbles():
    http = FakeHttp([page()], [HEAD, para("本文"), para("今回の無料鑑定では…"), para("案内")])
    sent = []
    Delivery(FakeNotion(http), lambda u, t, k: sent.append(t)).run_once()
    assert sent == [["本文", "今回の無料鑑定では…\n\n案内"]]


def test_document_blocks_one_block_per_paragraph():
    from bot.kantei import document_blocks
    from bot.delivery import extract_bubbles
    doc = "あさみ様\nありがとうございます。\n\n「a」\n「b」\n\n今回の無料鑑定では…\n\nおわり\n"
    blocks = document_blocks(doc)
    assert len(blocks) == 4
    got = extract_bubbles([HEAD] + [{"type": "paragraph", "paragraph": {"rich_text": [
        {"plain_text": r["text"]["content"]} for r in b["paragraph"]["rich_text"]]}} for b in blocks])
    assert got == ["あさみ様\nありがとうございます。\n\n「a」\n「b」", "今回の無料鑑定では…\n\nおわり"]


def test_split_long_text():
    parts = split_messages("\n".join(["あ" * 100] * 120), limit=4900)
    assert len(parts) == 3 and all(len(p) <= 4900 for p in parts)


class FakeResp:
    def __init__(self, data=None):
        self._d = data or {}

    def raise_for_status(self):
        pass

    def json(self):
        return self._d


class FakeHttp:
    def __init__(self, pages, blocks):
        self.pages, self.blocks, self.patches = pages, blocks, []

    def post(self, url, headers=None, json=None, timeout=None):
        assert json["filter"]["status"]["equals"] == "送付する"
        return FakeResp({"results": self.pages})

    def get(self, url, headers=None, params=None, timeout=None):
        return FakeResp({"results": self.blocks, "has_more": False})

    def patch(self, url, headers=None, json=None, timeout=None):
        self.patches.append(json["properties"])
        return FakeResp()


class FakeNotion:
    database_id = "db"

    def __init__(self, http):
        self.http = http

    def _headers(self):
        return {}


def page(uid="U1"):
    return {"id": "p1", "last_edited_time": "t", "properties": {
        "LINEユーザーID": {"rich_text": rt(uid)}, "メモ": {"rich_text": []}}}


def test_send_and_mark_sent():
    http = FakeHttp([page()], [HEAD, para("鑑定書です")])
    sent = []
    d = Delivery(FakeNotion(http), lambda u, t, k: sent.append((u, t, k)))
    assert d.run_once() == {"送付済み": 1}
    assert sent[0][0] == "U1" and sent[0][1] == ["鑑定書です"]
    assert http.patches[-1]["対応状況"]["status"]["name"] == "送付済み"


def test_empty_reading_is_error_and_not_sent():
    http = FakeHttp([page()], [HEAD, para("")])
    sent = []
    d = Delivery(FakeNotion(http), lambda *a: sent.append(a))
    assert d.run_once() == {"送付エラー": 1}
    assert not sent
    assert "書かれていません" in http.patches[-1]["メモ"]["rich_text"][0]["text"]["content"]


def test_line_error_marks_error_but_409_counts_as_sent():
    class E(Exception):
        def __init__(self, status):
            self.status = status

    for status, expected in ((400, "送付エラー"), (409, "送付済み")):
        http = FakeHttp([page()], [HEAD, para("本文")])

        def boom(*a, s=status):
            raise E(s)

        assert Delivery(FakeNotion(http), boom).run_once() == {expected: 1}
