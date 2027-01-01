"""受付が完了した無料鑑定を、Notionのデータベースにも1件ずつ追加する。

- 必要な環境変数：NOTION_TOKEN（Notionのインテグレーションの鍵）、NOTION_DATABASE_ID
- スプレッドシートの「受付記録」が正本。Notionへの追加に失敗しても受付は止めない（ログに残す）。
- 回答は、データベースに同じ名前の列（「記録名」と同じ名前）があればそこへ入れる。
  列が無い回答も、ページ本文に「質問：回答」の形で全部書くので、取りこぼさない。
"""

from __future__ import annotations

import logging
import threading
from datetime import datetime

import requests

log = logging.getLogger(__name__)

API = "https://api.notion.com/v1"
NOTION_VERSION = "2022-06-28"
TEXT_LIMIT = 2000  # Notionの1かたまりの文字数上限
# この見出しより下に書いた内容が、お客様のLINEに送られる（bot/delivery.py）
READING_HEADING = "✍️ 鑑定書（この下に書いた内容が、お客様のLINEに送られます）"


def _rich_text(value: str) -> list[dict]:
    value = value or ""
    chunks = [value[i:i + TEXT_LIMIT] for i in range(0, len(value), TEXT_LIMIT)] or [""]
    return [{"type": "text", "text": {"content": c}} for c in chunks[:100]]


def build_properties(schema: dict, number: int, user_id: str, answers: list[str],
                     labels: list[str], at: datetime) -> dict:
    """データベースの列の種類に合わせて、書き込む値を組み立てる。"""
    props: dict = {}
    title_name = next((n for n, p in schema.items() if p.get("type") == "title"), None)
    values = dict(zip(labels, answers))

    def put(name: str, value) -> None:
        prop = schema.get(name)
        if prop is None or value in (None, ""):
            return
        kind = prop.get("type")
        if kind == "rich_text":
            props[name] = {"rich_text": _rich_text(str(value))}
        elif kind == "select":
            props[name] = {"select": {"name": str(value)[:100].replace(",", "、")}}
        elif kind == "number":
            props[name] = {"number": value}
        elif kind == "date":
            props[name] = {"date": {"start": value}}
        elif kind == "title":
            props[name] = {"title": _rich_text(str(value))}

    if title_name:
        who = next((v for k, v in values.items() if k.startswith("ご本人")), "")
        props[title_name] = {"title": _rich_text(f"No.{number}　{who[:30]}".strip())}
    put("受付番号", number)
    put("受付日時", at.isoformat(timespec="seconds"))
    put("LINEユーザーID", user_id)
    for label, answer in values.items():
        if label != title_name:
            put(label, answer)
    return props


def build_children(answers: list[str], questions: list[str]) -> list[dict]:
    blocks = []
    for i, answer in enumerate(answers):
        question = questions[i] if i < len(questions) else f"質問{i + 1}"
        blocks.append({"object": "block", "type": "heading_3",
                       "heading_3": {"rich_text": _rich_text(question[:200])}})
        blocks.append({"object": "block", "type": "paragraph",
                       "paragraph": {"rich_text": _rich_text(answer)}})
    blocks = blocks[:96]
    blocks.append({"object": "block", "type": "divider", "divider": {}})
    blocks.append({"object": "block", "type": "heading_2",
                   "heading_2": {"rich_text": _rich_text(READING_HEADING)}})
    blocks.append({"object": "block", "type": "paragraph", "paragraph": {"rich_text": []}})
    return blocks


class NotionSink:
    def __init__(self, token: str, database_id: str, session=None):
        self.token = token
        self.database_id = database_id.replace("-", "").strip()
        self.http = session or requests.Session()
        self._schema: dict | None = None

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self.token}", "Notion-Version": NOTION_VERSION,
                "Content-Type": "application/json"}

    def fetch_database(self) -> dict:
        r = self.http.get(f"{API}/databases/{self.database_id}", headers=self._headers(), timeout=15)
        r.raise_for_status()
        return r.json()

    def schema(self) -> dict:
        if self._schema is None:
            self._schema = self.fetch_database().get("properties", {})
        return self._schema

    def add(self, number: int, user_id: str, answers: list[str], labels: list[str],
            questions: list[str], at: datetime) -> str:
        body = {
            "parent": {"database_id": self.database_id},
            "properties": build_properties(self.schema(), number, user_id, answers, labels, at),
            "children": build_children(answers, questions),
        }
        r = self.http.post(f"{API}/pages", headers=self._headers(), json=body, timeout=20)
        if r.status_code == 400:
            # 列の名前や種類が変わった可能性があるので、列の情報を読み直して1回だけやり直す
            self._schema = None
            body["properties"] = build_properties(self.schema(), number, user_id, answers, labels, at)
            r = self.http.post(f"{API}/pages", headers=self._headers(), json=body, timeout=20)
        r.raise_for_status()
        log.info("Notionに受付番号 %d を追加しました", number)
        return r.json().get("id", "")

    def reading_sent(self, user_id: str) -> bool:
        """この方に、鑑定書を送付済みか。"""
        r = self.http.post(f"{API}/databases/{self.database_id}/query", headers=self._headers(), timeout=10, json={
            "page_size": 1, "filter": {"and": [
                {"property": "LINEユーザーID", "rich_text": {"equals": user_id}},
                {"property": "対応状況", "status": {"equals": "送付済み"}}]}})
        r.raise_for_status()
        return bool(r.json().get("results"))

    def add_in_background(self, *args, after=None) -> None:
        """LINEへの返信を遅らせないよう、別の流れで書き込む。失敗はログに残す。
        after(page_id, {記録名: 回答}, LINEユーザーID) を渡すと、追加できたあとに続けて呼ぶ（鑑定書の自動作成）。"""

        def run():
            try:
                page_id = self.add(*args)
                if after and page_id:
                    number, user_id, answers, labels = args[:4]
                    after(page_id, dict(zip(labels, answers)), user_id)
            except Exception:  # noqa: BLE001
                log.exception("Notionへの追加に失敗しました（受付番号 %s）。受付記録シートには保存済みです", args[0])

        threading.Thread(target=run, daemon=True).start()
