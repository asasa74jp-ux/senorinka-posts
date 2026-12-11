"""Notionで「対応状況」が「送付する」になった鑑定書を、お客様のLINEへ自動で送る。

流れ：
  1. 鑑定書は、Notionの受付ページの見出し「✍️ 鑑定書（…）」の下に書く（Claudcordからの書き込みでも、手で貼っても同じ）
  2. 運用者が読んで直し、OKなら「対応状況」を「送付する」に変える
  3. このプログラムが1分ごとに確かめ、見出しより下の文章をLINEで送り、「送付済み」に変える
  うまく送れなかったときは「送付エラー」にして、理由を「メモ」の先頭に書く（何度も送らない）。
"""

from __future__ import annotations

import logging
import threading
import time
import uuid

from .notion import API, READING_HEADING

log = logging.getLogger(__name__)

STATUS_PROP = "対応状況"
SEND = "送付する"
SENT = "送付済み"
FAILED = "送付エラー"
LINE_TEXT_LIMIT = 4900  # LINEの1通は5000文字まで
MAX_MESSAGES = 5        # 1回で送れるのは5通まで

TEXT_TYPES = ("paragraph", "heading_1", "heading_2", "heading_3", "bulleted_list_item",
              "numbered_list_item", "quote", "callout", "toggle", "to_do")


def _plain(rich: list[dict]) -> str:
    return "".join(r.get("plain_text") or r.get("text", {}).get("content", "") for r in rich or [])


def block_text(block: dict) -> str | None:
    kind = block.get("type")
    if kind == "divider":
        return ""
    if kind not in TEXT_TYPES:
        return None
    text = _plain(block.get(kind, {}).get("rich_text", []))
    if kind == "bulleted_list_item":
        return "・" + text
    return text


def extract_reading(blocks: list[dict]) -> str | None:
    """見出しより下の文章を、LINEで送る形のテキストにする。見出しが無ければ None。"""
    start = None
    for i, b in enumerate(blocks):
        kind = b.get("type", "")
        if kind.startswith("heading") and "鑑定書" in _plain(b.get(kind, {}).get("rich_text", [])):
            start = i + 1
    if start is None:
        return None
    lines = []
    number = 0
    for b in blocks[start:]:
        if b.get("type") == "numbered_list_item":
            number += 1
            text = f"{number}. " + _plain(b["numbered_list_item"].get("rich_text", []))
        else:
            number = 0
            text = block_text(b)
        if text is not None:
            lines.append(text)
    return "\n".join(lines).strip()


def split_messages(text: str, limit: int = LINE_TEXT_LIMIT) -> list[str]:
    """長い鑑定書を、行の切れ目でLINEの1通に収まる長さに分ける。"""
    parts, current = [], ""
    for line in text.split("\n"):
        while len(line) > limit:
            if current:
                parts.append(current)
                current = ""
            parts.append(line[:limit])
            line = line[limit:]
        candidate = f"{current}\n{line}" if current else line
        if len(candidate) > limit:
            parts.append(current)
            current = line
        else:
            current = candidate
    if current.strip():
        parts.append(current)
    return [p.strip("\n") for p in parts if p.strip()]


class Delivery:
    def __init__(self, notion, push):
        """notion: NotionSink。push(user_id, texts, retry_key) でLINEへ送る関数。"""
        self.notion = notion
        self.push = push
        self.lock = threading.Lock()

    # ---- Notion ----
    def _query_ready(self) -> list[dict]:
        r = self.notion.http.post(
            f"{API}/databases/{self.notion.database_id}/query", headers=self.notion._headers(),
            json={"filter": {"property": STATUS_PROP, "status": {"equals": SEND}}, "page_size": 20},
            timeout=20)
        r.raise_for_status()
        return r.json().get("results", [])

    def _blocks(self, page_id: str) -> list[dict]:
        blocks, cursor = [], None
        for _ in range(10):
            params = {"page_size": 100}
            if cursor:
                params["start_cursor"] = cursor
            r = self.notion.http.get(f"{API}/blocks/{page_id}/children", headers=self.notion._headers(),
                                     params=params, timeout=20)
            r.raise_for_status()
            data = r.json()
            blocks += data.get("results", [])
            if not data.get("has_more"):
                break
            cursor = data.get("next_cursor")
        return blocks

    def _set_status(self, page: dict, status: str, reason: str = "") -> None:
        props: dict = {STATUS_PROP: {"status": {"name": status}}}
        if reason and "メモ" in page.get("properties", {}):
            old = _plain(page["properties"]["メモ"].get("rich_text", []))
            memo = f"【送付エラー】{reason}" + (f"\n{old}" if old else "")
            props["メモ"] = {"rich_text": [{"type": "text", "text": {"content": memo[:2000]}}]}
        r = self.notion.http.patch(f"{API}/pages/{page['id']}", headers=self.notion._headers(),
                                   json={"properties": props}, timeout=20)
        r.raise_for_status()

    # ---- 送信 ----
    def send_one(self, page: dict) -> str:
        """1件送る。結果（送付済み／送付エラー）を返す。"""
        props = page.get("properties", {})
        user_id = _plain(props.get("LINEユーザーID", {}).get("rich_text", [])).strip()
        if not user_id:
            self._set_status(page, FAILED, "LINEユーザーIDが空です")
            return FAILED
        text = extract_reading(self._blocks(page["id"]))
        if text is None:
            self._set_status(page, FAILED, f"見出し「{READING_HEADING}」が見つかりません")
            return FAILED
        if not text:
            self._set_status(page, FAILED, "見出しの下に鑑定書が書かれていません")
            return FAILED
        messages = split_messages(text)
        if len(messages) > MAX_MESSAGES:
            self._set_status(page, FAILED, "鑑定書が長すぎます（2万文字ほどまで）")
            return FAILED
        # 同じ内容を二重に送らないための番号（送信後に状態の書き換えが失敗しても、LINE側で重複を止める）
        retry_key = str(uuid.uuid5(uuid.NAMESPACE_URL, f"{page['id']}/{page.get('last_edited_time', '')}"))
        try:
            self.push(user_id, messages, retry_key)
        except Exception as exc:  # noqa: BLE001
            status = getattr(exc, "status", None)
            if status != 409:  # 409 = すでに送信済み
                self._set_status(page, FAILED, f"LINEに送れませんでした（{status or type(exc).__name__}）。"
                                 "ブロックされているか、別のLINEアカウントで受け付けた方かもしれません")
                return FAILED
        self._set_status(page, SENT)
        log.info("鑑定書を送りました（%s）", page.get("id"))
        return SENT

    def run_once(self) -> dict:
        results: dict = {}
        if not self.lock.acquire(blocking=False):
            return results
        try:
            for page in self._query_ready():
                try:
                    result = self.send_one(page)
                except Exception:  # noqa: BLE001
                    log.exception("鑑定書の送信中にエラー（%s）", page.get("id"))
                    result = "エラー"
                results[result] = results.get(result, 0) + 1
        finally:
            self.lock.release()
        return results

    def start(self, interval: int = 60) -> None:
        def loop():
            while True:
                try:
                    self.run_once()
                except Exception:  # noqa: BLE001
                    log.exception("鑑定書の自動送信の確認に失敗しました")
                time.sleep(interval)

        threading.Thread(target=loop, daemon=True, name="delivery").start()
