"""鑑定書ができたら、せのりんかさんのLINEに全文と「送る」ボタンを届ける。

・お客様へ送るのは、せのりんかさんのLINE（「設定」の「自分のLINEユーザーID」）でボタンを押したときだけ
・送る文章は、押した時点のNotionの本文（直してから押せば、直した文が届く）
・止めたいときは「設定」に「鑑定書のLINEお知らせ」＝停止
"""

from __future__ import annotations

import logging
import re
import uuid

from linebot.v3.messaging import ButtonsTemplate, PostbackAction, TemplateMessage, TextMessage

from .delivery import SEND, SENT, FAILED, STATUS_PROP, extract_bubbles, split_messages
from .notion import API

log = logging.getLogger(__name__)

SETTING = "鑑定書のLINEお知らせ"
PREFIX = "send:"
READY = "鑑定文作成中"
MAX_PER_PUSH = 5


def _plain(prop: dict) -> str:
    return "".join(r.get("plain_text") or r.get("text", {}).get("content", "")
                   for r in prop.get("rich_text", prop.get("title", [])) or [])


class Approval:
    def __init__(self, store, delivery, push):
        """store: ContentStore。delivery: Delivery。push(user_id, messages, retry_key) でLINEへ送る関数。"""
        self.store = store
        self.delivery = delivery
        self.push = push

    def _page(self, page_id: str) -> dict:
        notion = self.delivery.notion
        r = notion.http.get(f"{API}/pages/{page_id}", headers=notion._headers(), timeout=20)
        r.raise_for_status()
        return r.json()

    @staticmethod
    def _label(page: dict) -> str:
        number = page.get("properties", {}).get("受付番号", {}).get("number")
        return f"No.{int(number)}" if number is not None else "この受付"

    # ---- お知らせ ----
    def notify(self, page_id: str) -> None:
        content = self.store.get(max_age=30)
        owner = content.owner_id
        if not owner or content.setting(SETTING).strip() == "停止":
            return
        page = self._page(page_id)
        props = page.get("properties", {})
        label = self._label(page)
        title = next((_plain(p) for p in props.values() if p.get("type") == "title"), "")
        memo = _plain(props.get("メモ", {}))[:1500]
        url = page.get("url", "")
        bubbles = extract_bubbles(self.delivery._blocks(page_id))
        status = (props.get(STATUS_PROP, {}).get("status") or {}).get("name")
        if status != READY or not bubbles:
            messages = [TextMessage(text=f"⚠ {title or label}\n鑑定書を確認してください（このままでは送れません）。\n\n{memo}\n\n{url}"[:4900])]
        else:
            head = f"{title or label} の鑑定書ができました。\n次のメッセージが、お客様に届く文です。\n\n{memo}\n\n直すときはこちら\n{url}"
            button = TemplateMessage(
                altText=f"{label}を送る",
                template=ButtonsTemplate(
                    text=f"{label}の鑑定書を、最後まで読んでから押してください。",
                    actions=[PostbackAction(label=f"{label}を送る", data=PREFIX + page_id,
                                            displayText=f"{label}を送る")]))
            messages = ([TextMessage(text=head[:4900])]
                        + [TextMessage(text=m) for b in bubbles for m in split_messages(b)] + [button])
        for i in range(0, len(messages), MAX_PER_PUSH):
            self.push(owner, messages[i:i + MAX_PER_PUSH], str(uuid.uuid4()))

    # ---- ボタン ----
    def handle(self, user_id: str, data: str) -> str | None:
        """ボタンが押されたときの返事。せのりんかさん以外や、関係ないボタンは None（何もしない）。"""
        if not data.startswith(PREFIX) or not user_id or user_id != self.store.get(max_age=30).owner_id:
            return None
        page_id = data[len(PREFIX):]
        if not re.fullmatch(r"[0-9a-fA-F-]{32,36}", page_id):
            return None
        with self.delivery.lock:  # 2回押しても、自動送信と重なっても、二重に送らない
            page = self._page(page_id)
            parent = str(page.get("parent", {}).get("database_id", "")).replace("-", "")
            if parent != self.delivery.notion.database_id:
                return None
            label = self._label(page)
            status = (page.get("properties", {}).get(STATUS_PROP, {}).get("status") or {}).get("name")
            if status == SENT:
                return f"{label}は、もう送付済みです。"
            if status not in (READY, SEND, FAILED):
                return f"{label}は、まだ送れる状態ではありません（{status}）。"
            if self.delivery.send_one(page) == SENT:
                return f"{label}をお客様に送りました。"
            return f"{label}は送れませんでした。Notionのメモを確認してください。\n{page.get('url', '')}"
