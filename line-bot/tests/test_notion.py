from datetime import datetime

from conftest import test_tables as fresh_tables
from bot.content import ContentStore
from bot.notion import NotionSink, build_properties
from bot.records import JST, MemoryRecords
from bot.router import Router

SCHEMA = {
    "受付": {"type": "title"}, "受付番号": {"type": "number"}, "受付日時": {"type": "date"},
    "対応状況": {"type": "status"}, "流入元": {"type": "select"},
    "ご本人（お名前・生年月日）": {"type": "rich_text"}, "今一番苦しいこと": {"type": "rich_text"},
    "LINEユーザーID": {"type": "rich_text"},
}
AT = datetime(2026, 12, 7, 21, 5, tzinfo=JST)


def test_build_properties():
    p = build_properties(SCHEMA, 12, "Uabc", ["Instagram", "さくら 1990/1/1", "x" * 2500, "列なし"],
                         ["流入元", "ご本人（お名前・生年月日）", "今一番苦しいこと", "存在しない列"], AT)
    assert p["受付"]["title"][0]["text"]["content"] == "No.12　さくら 1990/1/1"
    assert p["受付番号"] == {"number": 12}
    assert p["受付日時"] == {"date": {"start": "2026-12-07T21:05:00+09:00"}}
    assert p["流入元"] == {"select": {"name": "Instagram"}}
    assert len(p["今一番苦しいこと"]["rich_text"]) == 2  # 2000文字ごとに分割
    assert p["LINEユーザーID"]["rich_text"][0]["text"]["content"] == "Uabc"
    assert "存在しない列" not in p and "対応状況" not in p  # 対応状況は既定値「未対応」に任せる


class FakeResp:
    def __init__(self, status, data=None):
        self.status_code, self._data = status, data or {}

    def json(self):
        return self._data

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)


class FakeHttp:
    def __init__(self, post_statuses=(200,)):
        self.posts, self.gets = [], 0
        self.post_statuses = list(post_statuses)

    def get(self, url, headers, timeout):
        self.gets += 1
        assert headers["Authorization"] == "Bearer tok"
        return FakeResp(200, {"properties": SCHEMA})

    def post(self, url, headers, json, timeout):
        self.posts.append(json)
        return FakeResp(self.post_statuses.pop(0) if self.post_statuses else 200)


def test_add_posts_page_with_body_backup():
    http = FakeHttp()
    sink = NotionSink("tok", "42f3c524-caa4-8112-93e6-f505358efcf3", http)
    sink.add(1, "U1", ["X", "列なしの回答"], ["流入元", "なし"], ["どちらから？", "質問2"], AT)
    body = http.posts[0]
    assert body["parent"] == {"database_id": "42f3c524caa4811293e6f505358efcf3"}
    texts = [b[b["type"]]["rich_text"][0]["text"]["content"] for b in body["children"][:4]]
    assert texts == ["どちらから？", "X", "質問2", "列なしの回答"]


def test_add_retries_once_after_schema_refresh():
    http = FakeHttp(post_statuses=(400, 200))
    sink = NotionSink("tok", "db", http)
    sink.add(1, "U1", ["X"], ["流入元"], ["q"], AT)
    assert len(http.posts) == 2 and http.gets == 2


def test_router_calls_on_receipt_and_survives_failure():
    calls = []
    tables = fresh_tables()
    for row in tables["設定"]:
        if row["項目"] == "診断の受付":
            row["値"] = "受付中"

    class Src:
        def read_tables(self):
            return tables

    def boom(*args):
        calls.append(args)
        raise RuntimeError("notion down")

    recs = MemoryRecords()
    r = Router(ContentStore(Src(), 300), records=recs, on_receipt=boom)
    r.handle_text("u1", "診断")
    r.handle_text("u1", "片思い")
    r.handle_text("u1", "1週間以内")
    done = r.handle_text("u1", "知りたい")
    assert "受付番号 1番" in done[0].text  # Notionが失敗しても受付は完了
    assert len(recs.receipts) == 1
    number, user, answers, labels, questions, _ = calls[0]
    assert (number, user, labels) == (1, "u1", ["関係", "回答2", "知りたいこと"])
    assert questions[0].startswith("今、彼とは")
