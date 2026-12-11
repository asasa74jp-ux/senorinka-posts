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
