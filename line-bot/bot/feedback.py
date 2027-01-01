"""「感想」と送られたときに、お礼のカードを1枚返す。

- カードは大アルカナ22枚の正位置だけ。文は決まったもの（シートの「感想カード」タブ）を使い、AIには書かせない
- お礼は1人1回。感想は「感想」タブに保存し、せのりんかさんのLINEに知らせる
- 命・お金・苦情の言葉があるとき、鑑定書をまだ送っていない方には、自動で返さず知らせるだけにする
- ログに、お名前と感想の中身を出さない
"""

from __future__ import annotations

import logging
import random
import re
import threading
import unicodedata
from collections import deque

from .records import now_jst

log = logging.getLogger(__name__)

START_RE = re.compile(r"^[\s「『【\[(<〈《]*感想")
TRIM = " \t\r\n\u3000「」『』【】[]()<>〈〉《》:：、。・,.!！?？~〜ー-"
LIFE_WORDS = ["死にたい", "死にたく", "しにたい", "消えたい", "自殺", "自傷", "殺", "暴力", "殴", "つきまとい", "ストーカー"]
MONEY_WORDS = ["返金", "詐欺", "訴え", "解約", "苦情", "弁護士", "消費者センター"]
APPLY_WORD = "本鑑定希望"


def _nfkc(text: str) -> str:
    return unicodedata.normalize("NFKC", text or "")


def is_feedback(text: str) -> bool:
    return bool(START_RE.match(_nfkc(text)))


def body_of(text: str) -> str:
    """「感想　当たっていました　掲載OK」→「当たっていました」。中身が無ければ空。"""
    rest = START_RE.sub("", _nfkc(text), count=1)
    rest = re.sub(r"掲載\s*ok", "", rest, flags=re.I).replace(APPLY_WORD, "")
    return rest.strip(TRIM)


class Feedback:
    def __init__(self, records, reading_sent=None, notify=None, rng=None):
        """reading_sent(user_id) で鑑定書を送付済みか調べ、notify(文) でせのりんかさんに知らせる。"""
        self.records = records
        self.reading_sent = reading_sent
        self.notify = notify
        self.rng = rng or random.SystemRandom()
        self._lock = threading.Lock()
        self._seen: deque[str] = deque(maxlen=500)

    def handle(self, user_id: str, raw_text: str, content, name: str = "", event_id: str = "") -> list[str]:
        """返す文のリスト（自動で返さないときは空）。"""
        with self._lock:  # 続けて届いても、お礼は1回だけにする
            if event_id:
                if event_id in self._seen:
                    return []
                self._seen.append(event_id)
            return self._handle(user_id, raw_text, content, name, event_id)

    def _handle(self, user_id, raw_text, content, name, event_id) -> list[str]:
        text = _nfkc(raw_text)
        rows = self.records.list_feedback()
        if event_id and any(r["通知ID"] == event_id for r in rows):
            return []

        def save(result: str, card: str = "") -> None:
            self.records.append_feedback({
                "日時": now_jst().strftime("%Y-%m-%d %H:%M:%S"), "ユーザーID": user_id,
                "感想": raw_text.strip()[:2000],
                "掲載": "掲載OK" if re.search(r"掲載\s*ok", text, re.I) else "掲載不可",
                "カード": card, "対応": result, "通知ID": event_id})

        def hold(result: str, message: str) -> list[str]:
            save(result)
            self._tell(message + "\n自動ではお返事していません。公式LINEのトークをご確認ください。")
            return []

        if any(w in text for w in LIFE_WORDS):
            return hold("自動返信なし（命・安全）", "【至急】感想の中に、命や安全にかかわる言葉があります。")
        if any(w in text for w in MONEY_WORDS):
            return hold("自動返信なし（お金・苦情）", "感想の中に、お金や苦情にかかわる言葉があります。")
        try:
            sent = bool(self.reading_sent and self.reading_sent(user_id))
        except Exception:  # noqa: BLE001
            log.exception("鑑定書を送付済みか調べられませんでした")
            return hold("自動返信なし（送付済みか不明）", "感想が1件届きました。鑑定書を送付済みか確かめられませんでした。")
        if not sent:
            return hold("自動返信なし（鑑定書が未送付）", "鑑定書をまだお送りしていない方から、感想が1件届きました。")

        applied = APPLY_WORD in text
        extra = "\n【本鑑定希望】も入っています。お返事をお願いします。" if applied else ""
        if not body_of(raw_text):
            if applied:
                self._tell("「感想」のメッセージに【本鑑定希望】が入っています。お返事をお願いします。")
            return [content.text("感想_一言お願い")]
        if any(r["ユーザーID"] == user_id and r["カード"] for r in rows):
            save("2回目の文")
            self._tell("2回目の感想が1件届きました。" + extra)
            return [content.text("感想_2回目")]
        if not content.cards:
            return hold("自動返信なし（カードの文がない）", "感想が1件届きましたが、「感想カード」タブが読めませんでした。")
        card, message = self.rng.choice(content.cards)
        save("お礼カード", card)  # 先に記録する（2枚送らないため）
        self._tell("感想が1件届き、お礼のカードをお返ししました。" + extra)
        thanks = (content.text("感想_お礼").replace("{お名前}", name or "お客")
                  .replace("{カード}", card).replace("{メッセージ}", message))
        return [thanks]

    def _tell(self, message: str) -> None:
        if self.notify is None:
            return
        try:
            self.notify(message + "\n（感想はスプレッドシートの「感想」タブにあります）")
        except Exception:  # noqa: BLE001 - 知らせに失敗しても、お客様への返事は止めない
            log.exception("感想のお知らせを送れませんでした")
