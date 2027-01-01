"""Notionで「対応状況」が「送付する」になった鑑定書を、お客様のLINEへ自動で送る。

流れ：
  1. 鑑定書は、Notionの受付ページの見出し「✍️ 鑑定書（…）」の下に書く（Claudcordからの書き込みでも、手で貼っても同じ）
  2. 運用者が読んで直し、OKなら「対応状況」を「送付する」に変える
  3. このプログラムが1分ごとに確かめ、見出しより下の文章をLINEで送り、「送付済み」に変える
  うまく送れなかったときは「送付エラー」にして、理由を「メモ」の先頭に書く（何度も送らない）。
"""

from __future__ import annotations

import logging
import re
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


LIST_TYPES = ("bulleted_list_item", "numbered_list_item", "to_do")
# 吹き出しを分ける位置（区切り線が無いときは、この言葉で始まる段落の手前で分ける）
BUBBLE_BREAK_START = "今回の無料鑑定では"


def _join(items: list[tuple[str, str]], line_mode: bool) -> str:
    """ブロックの並びを、改行と空行を保った文章にする。"""
    out = ""
    prev = None
    for kind, text in items:
        if kind == "blank":
            out += "\n"
            prev = kind
            continue
        if not out:
            out = text
        elif line_mode or (kind in LIST_TYPES and prev in LIST_TYPES):
            out += "\n" + text
        else:
            out += "\n\n" + text
        prev = kind
    return re.sub(r"\n{3,}", "\n\n", out).strip("\n")


def extract_bubbles(blocks: list[dict]) -> list[str] | None:
    """見出しより下の文章を、LINEの吹き出しごとのテキストにする。見出しが無ければ None。

    ・1段落＝1ブロック（段落の中は改行）でも、1行＝1ブロック（段落の間に空のブロック）でも、
      Notionで見えている改行と空行のまま送る
    ・区切り線（---）の位置で吹き出しを分ける。区切り線が無いときは「今回の無料鑑定では」の手前で分ける
    """
    start = None
    for i, b in enumerate(blocks):
        kind = b.get("type", "")
        if kind.startswith("heading") and "鑑定書" in _plain(b.get(kind, {}).get("rich_text", [])):
            start = i + 1
    if start is None:
        return None
    groups: list[list[tuple[str, str]]] = [[]]
    has_divider = False
    number = 0
    for b in blocks[start:]:
        kind = b.get("type", "")
        if kind == "divider":
            has_divider = True
            groups.append([])
            continue
        if kind == "numbered_list_item":
            number += 1
            text = f"{number}. " + _plain(b["numbered_list_item"].get("rich_text", []))
        else:
            number = 0
            text = block_text(b)
        if text is None:
            continue
        text = text.replace("\r\n", "\n").rstrip()
        groups[-1].append(("blank", "") if not text.strip() else (kind, text))
    if not has_divider:
        items = groups[0]
        for i, (kind, text) in enumerate(items):
            if i > 0 and kind != "blank" and text.lstrip().startswith(BUBBLE_BREAK_START):
                # すぐ上が「━━━」の見出しなら、見出しごと2つ目の吹き出しに入れる
                j = i - 1
                while j > 0 and items[j][0] == "blank":
                    j -= 1
                if j > 0 and items[j][1].lstrip().startswith("━"):
                    i = j
                groups = [items[:i], items[i:]]
                break
    all_items = [it for g in groups for it in g]
    # 空のブロックで段落を区切っている書き方（1行＝1ブロック）なら、ブロック同士は1つの改行でつなぐ。
    # 見出しのすぐ下の空の行や、手で足した空の行が少しあるだけなら、1段落＝1ブロックとして空行を残す
    while all_items and all_items[0][0] == "blank":
        all_items.pop(0)
    while all_items and all_items[-1][0] == "blank":
        all_items.pop()
    blanks = sum(kind == "blank" for kind, _ in all_items)
    solid = len(all_items) - blanks
    multi = sum("\n" in text for _, text in all_items)  # 中に改行がある段落が多ければ、1段落＝1ブロックの書き方
    line_mode = blanks > 0 and blanks * 3 >= solid and multi * 5 < solid
    bubbles = [_join(g, line_mode) for g in groups]
    return [b for b in bubbles if b.strip()]


def extract_reading(blocks: list[dict]) -> str | None:
    """見出しより下の文章を、1つのテキストにする（吹き出しの間は空行）。見出しが無ければ None。"""
    bubbles = extract_bubbles(blocks)
    return None if bubbles is None else "\n\n".join(bubbles)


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
        bubbles = extract_bubbles(self._blocks(page["id"]))
        if bubbles is None:
            self._set_status(page, FAILED, f"見出し「{READING_HEADING}」が見つかりません")
            return FAILED
        if not bubbles:
            self._set_status(page, FAILED, "見出しの下に鑑定書が書かれていません")
            return FAILED
        messages = [m for b in bubbles for m in split_messages(b)]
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
