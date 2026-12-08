"""LINEとのやり取りの記録（Botが起動してから・メモリのみ）。/status で原因を探すために使う。

メッセージの中身やユーザーIDは記録しない（件数と時刻、エラーの種類だけ）。
"""

from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone

JST = timezone(timedelta(hours=9))
_lock = threading.Lock()
_counts = {"受信": 0, "署名エラー": 0, "返信成功": 0, "返信エラー": 0}
_last: dict[str, str] = {}


def _now() -> str:
    return datetime.now(JST).strftime("%m/%d %H:%M:%S")


def record(kind: str, detail: str = "") -> None:
    with _lock:
        _counts[kind] = _counts.get(kind, 0) + 1
        _last[kind] = _now() + (f"（{detail}）" if detail else "")


def snapshot() -> tuple[dict[str, int], dict[str, str]]:
    with _lock:
        return dict(_counts), dict(_last)
