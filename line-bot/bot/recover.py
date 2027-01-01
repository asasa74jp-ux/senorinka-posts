"""作成が途中で止まった鑑定書（再起動などで「未対応」のまま残った受付）を、自動で作り直す。

対象は「対応状況＝未対応」「メモが空」「受付から10分〜24時間」の受付だけ。
作り直す前にメモへ印を書くので、同じ受付を何度も作り直すことはない。送るのは今までどおり「送付する」にしたときだけ。
"""

from __future__ import annotations

import logging
import threading
import time
from datetime import timedelta

from .records import now_jst
from .delivery import extract_bubbles
from .notion import API
from .router import ITOYOMI_LABELS, ITOYOMI_QUESTIONS

log = logging.getLogger(__name__)

WAIT = timedelta(minutes=10)  # 作成中のものに手を出さないための待ち時間
OLDEST = timedelta(hours=24)  # これより前の受付は触らない
INTERVAL = 300
RETRYING = "【作り直し中】作成が途中で止まったため、自動で作り直しています。"
HAS_TEXT = "【要確認】自動作成が途中で止まった可能性があります。鑑定書を最後まで読んでから送ってください。"
UNREADABLE = "【自動で作り直せませんでした】受付内容を読み取れませんでした。"


def _plain(block: dict) -> str:
    rich = block.get(block.get("type", ""), {}).get("rich_text", [])
    return "".join(r.get("plain_text") or r.get("text", {}).get("content", "") for r in rich)


def values_from_page(blocks: list[dict], questions) -> dict[str, str] | None:
    """受付ページの「質問（見出し）→回答（次の段落）」から、受付したときと同じ形の回答を組み立てる。"""
    pairs = []
    for i, b in enumerate(blocks):
        if b.get("type") == "divider":
            break
        if b.get("type") == "heading_3" and i + 1 < len(blocks):
            pairs.append((_plain(b), _plain(blocks[i + 1])))
    if not pairs:
        return None
    if any(q == ITOYOMI_QUESTIONS[-1] for q, _ in pairs):  # 糸よみの申し込み
        labels = dict(zip(ITOYOMI_QUESTIONS, ITOYOMI_LABELS))
    else:
        labels = {q.text[:200]: q.label for q in questions}
    if any(q not in labels for q, _ in pairs):
        return None
    return {labels[q]: a for q, a in pairs}


def stalled_pages(notion) -> list[dict]:
    now = now_jst()
    r = notion.http.post(
        f"{API}/databases/{notion.database_id}/query", headers=notion._headers(), timeout=20,
        json={"page_size": 10, "filter": {"and": [
            {"property": "対応状況", "status": {"equals": "未対応"}},
            {"property": "メモ", "rich_text": {"is_empty": True}},
            {"property": "受付日時", "date": {"on_or_after": (now - OLDEST).isoformat(timespec="seconds")}},
            {"property": "受付日時", "date": {"on_or_before": (now - WAIT).isoformat(timespec="seconds")}}]}})
    r.raise_for_status()
    return r.json().get("results", [])


def recover(writer) -> int:
    """止まった受付を1件ずつ作り直す。作り直した件数を返す。"""
    done = 0
    for page in stalled_pages(writer.notion):
        page_id = page["id"]
        try:
            blocks = writer.recipe._blocks(page_id)
            if extract_bubbles(blocks):  # 本文は入っている：二重に書き足さない
                writer._patch_page(page_id, None, HAS_TEXT)
                continue
            values = values_from_page(blocks, writer.content().questions)
            user_id = "".join(r.get("plain_text", "") for r in
                              page.get("properties", {}).get("LINEユーザーID", {}).get("rich_text", [])).strip()
            if values is None or not user_id:
                writer._patch_page(page_id, None, UNREADABLE)
                continue
            writer._patch_page(page_id, None, RETRYING)
            log.warning("途中で止まった鑑定書を作り直します（%s）", page_id)
            writer.write(page_id, values, user_id)
            done += 1
        except Exception:  # noqa: BLE001
            log.exception("鑑定書の作り直しに失敗しました（%s）", page_id)
    return done


def start(writer, interval: int = INTERVAL) -> None:
    def loop():
        while True:
            time.sleep(interval)  # 起動してすぐは動かさない
            try:
                recover(writer)
            except Exception:  # noqa: BLE001
                log.exception("止まった鑑定書の確認に失敗しました")

    threading.Thread(target=loop, daemon=True, name="recover").start()
