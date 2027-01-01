import threading
from types import SimpleNamespace

from bot.approve import Approval

OWNER = "Uowner"
PAGE = "4483c524caa481229f89ebaef6d4062c"


def make(status="鑑定文作成中", settings=""):
    state = {"status": status}
    page = lambda: {"id": PAGE, "url": "https://example.invalid/p", "parent": {"database_id": "db-1"},
                    "properties": {"受付番号": {"type": "number", "number": 7},
                                   "受付": {"type": "title", "title": [{"plain_text": "No.7　テスト"}]},
                                   "対応状況": {"type": "status", "status": {"name": state["status"]}},
                                   "メモ": {"type": "rich_text", "rich_text": [{"plain_text": "【添削済み】"}]}}}
    blocks = [{"type": "heading_2", "heading_2": {"rich_text": [{"plain_text": "鑑定書"}]}},
              {"type": "paragraph", "paragraph": {"rich_text": [{"plain_text": "本文です"}]}}]

    def send_one(p):
        state["status"] = "送付済み"
        return "送付済み"

    http = SimpleNamespace(get=lambda *a, **k: SimpleNamespace(raise_for_status=lambda: None, json=page))
    notion = SimpleNamespace(http=http, _headers=dict, database_id="db1")
    delivery = SimpleNamespace(notion=notion, lock=threading.Lock(), _blocks=lambda i: blocks, send_one=send_one)
    content = SimpleNamespace(owner_id=OWNER, setting=lambda k: settings)
    pushed = []
    approval = Approval(SimpleNamespace(get=lambda max_age=0: content), delivery,
                        lambda u, m, k: pushed.append((u, m)))
    return approval, pushed


def test_owner_gets_full_text_and_button():
    approval, pushed = make()
    approval.notify(PAGE)
    assert [u for u, _ in pushed] == [OWNER]
    messages = pushed[0][1]
    assert messages[1].text == "本文です"
    assert messages[-1].template.actions[0].data == "send:" + PAGE


def test_button_sends_once_and_only_for_owner():
    approval, _ = make()
    assert approval.handle("Ucustomer", "send:" + PAGE) is None
    assert approval.handle(OWNER, "send:" + PAGE) == "No.7をお客様に送りました。"
    assert approval.handle(OWNER, "send:" + PAGE) == "No.7は、もう送付済みです。"


def test_unready_reading_has_no_button_and_can_be_stopped():
    approval, pushed = make(status="未対応")
    approval.notify(PAGE)
    assert len(pushed[0][1]) == 1
    assert "まだ送れる状態ではありません" in approval.handle(OWNER, "send:" + PAGE)
    stopped, pushed = make(settings="停止")
    stopped.notify(PAGE)
    assert not pushed
