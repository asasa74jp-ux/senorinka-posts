"""受け取ったメッセージに対して、何を返すかを決める（LINEに依存しない部分）。"""

from __future__ import annotations

import logging
import re
import threading
import unicodedata
from dataclasses import dataclass, field
from datetime import timedelta

from .content import Content, ContentStore, split_items
from .feedback import is_feedback
from .records import MemoryRecords, Session, now_jst
from .state import MemoryState

log = logging.getLogger(__name__)

OMIKUJI_MODE = "omikuji"
OMIKUJI_WAIT_SECONDS = 30 * 60  # 「おみくじ」のあと、番号を待つ時間
DIAGNOSIS_SESSION_HOURS = 6  # 診断の途中経過を覚えておく時間
SETTINGS_MAX_AGE = 30  # 受付スイッチ・上限は、30秒以内の最新の値で判断する
ANSWER_MAX_CHARS = 2000
OPEN_VALUES = {"受付中", "受付", "開始", "オン", "on", "はい", "yes"}

# 糸よみアプリ（公式LINEの特典）が作る申し込み文
ITOYOMI_MARK = "【糸よみ鑑定のお申し込み】"
ITOYOMI_SAMPLE_MARK = "これは見本です"
ITOYOMI_SAMPLE_TEXT = ("この申し込み文は、まだ見本のままです🌙\n"
                       "糸よみのページで、あなたと彼の生年月日を入れて「ふたりの糸を詠む」を押してから、"
                       "もう一度申し込み文を送ってくださいね。")
# 糸よみの項目 → 受付記録・Notionの列名（無料鑑定の質問の「記録名」とそろえる）
ITOYOMI_LABELS = ["流入元", "ご本人（お名前・生年月日）", "お相手様（お名前・生年月日）",
                  "現状とお相手様との関係", "今一番苦しいこと", "本当はどうなりたいか・知りたいこと", "糸よみの結果"]
ITOYOMI_QUESTIONS = ["知ったきっかけ", "あなたの生年月日", "彼の生年月日", "今のふたり",
                     "今いちばんのお悩み", "なりたい未来", "糸よみの結果"]


def clean_display_name(name: str) -> str:
    """LINEの表示名から、絵文字や記号を外す（「🌹Ai🌹」→「Ai」）。"""
    kept = "".join(ch for ch in unicodedata.normalize("NFKC", name or "")
                   if unicodedata.category(ch)[0] in "LN" or ch in " ー・")
    return kept.strip()[:20]


def parse_itoyomi(raw_text: str) -> dict[str, str]:
    """糸よみの申し込み文を「項目名→内容」にする。"""
    fields: dict[str, str] = {}
    summary = ""
    for line in (raw_text or "").splitlines():
        line = line.strip()
        if line.startswith("■"):
            body = line[1:].strip()
            if body.startswith("【糸よみの結果】"):
                summary = body.replace("【糸よみの結果】", "", 1).strip()
                continue
            key, sep, value = body.partition("：")
            if not sep:
                key, sep, value = body.partition(":")
            if sep:
                fields[key.strip()] = value.strip()
    if summary:
        fields["糸よみの結果"] = summary
    return fields


def source_of(value: str) -> str:
    """「X（旧Twitter）の投稿」→「X」のように、Notionの流入元の選択肢にそろえる。"""
    v = unicodedata.normalize("NFKC", value or "")
    for choice in ("Threads", "Instagram", "note"):
        if choice.lower() in v.lower():
            return choice
    if "X" in v or "Twitter" in v:
        return "X"
    return "その他"


def itoyomi_answers(fields: dict[str, str], display_name: str = "") -> list[str]:
    """申し込み文の内容を、無料鑑定と同じ並びの回答にする。"""
    def get(key: str) -> str:
        value = fields.get(key, "").strip()
        return "" if value in ("（未記入）", "未選択") else value[:ANSWER_MAX_CHARS]

    name = clean_display_name(display_name) or "お客"
    his = get("彼の生年月日")
    return [
        source_of(get("知ったきっかけ")),
        f"{name}　{get('あなたの生年月日')}".strip(),
        f"彼　{his}" if his and his != "わからない" else "彼",
        get("今のふたり"),
        get("今いちばんのお悩み"),
        get("なりたい未来"),
        get("糸よみの結果"),
    ]


@dataclass
class Reply:
    text: str
    quick_replies: list[str] = field(default_factory=list)


def normalize(text: str) -> str:
    """全角数字・全角英字などを半角にそろえ、前後の空白を取る。"""
    return unicodedata.normalize("NFKC", text or "").strip()


_NUMBER_RE = re.compile(r"^(\d{1,3})\s*番?$")


def parse_number(text: str) -> int | None:
    m = _NUMBER_RE.match(text)
    return int(m.group(1)) if m else None


def is_open(value: str) -> bool:
    return normalize(value).lower() in OPEN_VALUES


def parse_limit(value: str) -> int:
    """受付上限を数値にする。読めない値のときは、受けすぎを防ぐため 0（締め切り扱い）にする。"""
    try:
        return max(int(float(normalize(value))), 0)
    except ValueError:
        log.error("「診断の受付上限」が数字ではありません: %r（締め切り扱いにします）", value)
        return 0


class Router:
    def __init__(self, store: ContentStore, state: MemoryState | None = None, records=None,
                 on_receipt=None, feedback=None):
        self.store = store
        self.feedback = feedback  # 感想のお礼カード（bot.feedback.Feedback）
        # 受付が完了したときに呼ぶ処理（Notionへの追加など）。受付そのものとは切り離す
        self.on_receipt = on_receipt
        self.state = state or MemoryState()
        self.records = records if records is not None else MemoryRecords()
        # 受付番号の重複・上限超えを防ぐため、診断の処理は1人ずつ順番に行う
        self._diagnosis_lock = threading.Lock()

    # ---- 入口 ----
    def handle_follow(self, user_id: str, display_name: str = "") -> list[Reply]:
        """友だち追加（ブロック解除）されたときのあいさつ。{お名前}はLINEの表示名に置き換える。"""
        content = self.store.get()
        value = content.setting("あいさつのボタン")
        buttons = [] if normalize(value) == "なし" else split_items(value)
        text = content.text("あいさつ").replace("{お名前}", display_name.strip() or "お客")
        return [Reply(text, buttons[:13])]

    def handle_text(self, user_id: str, raw_text: str, name_of=None, event_id: str = "") -> list[Reply]:
        """name_of(user_id) でLINEの表示名を取る（糸よみの申し込みで、お名前の代わりに使う）。"""
        content = self.store.get()
        text = normalize(raw_text)

        # 0. 糸よみアプリの申し込み文なら、そのまま無料鑑定として受け付ける
        if ITOYOMI_MARK in (raw_text or ""):
            return self._itoyomi_apply(user_id, raw_text, name_of, content)

        # 1. 「おみくじ」「診断」に完全一致したら、何の途中でもそれを始める
        exact_action = next(
            (k.action for k in content.keywords if k.action and k.keyword == text), ""
        )
        if exact_action:
            return self._run_action(exact_action, user_id, content)

        # 2. 診断の途中なら、送られた文は回答として受け取る（キーワード応答より優先）
        try:
            with self._diagnosis_lock:
                session = self._active_session(user_id)
                if session is not None:
                    return self._diagnosis_answer(user_id, text, raw_text, session, content)
        except Exception:  # noqa: BLE001 - シートに書けない等。お客さまには一言返す
            log.exception("診断の処理中にエラーが起きました")
            return [Reply(content.text("診断_エラー"))]

        # 「感想」で始まるメッセージには、お礼のカードを返す
        if self.feedback is not None and is_feedback(raw_text):
            content = self.store.get(max_age=SETTINGS_MAX_AGE)
            if content.enabled_for("感想のお礼カード", user_id):
                return self._feedback_reply(user_id, raw_text, name_of, event_id, content)

        # 3. おみくじの番号待ちなら、番号として受け取る
        if self.state.get(user_id) == OMIKUJI_MODE:
            replies = self._omikuji_answer(user_id, text, content)
            if replies is not None:
                return replies

        # 4. キーワード応答の表（完全一致を先に、そのあと「含む」を表の上から順に）
        rule = next((k for k in content.keywords if k.keyword == text), None)
        if rule is None:
            rule = next((k for k in content.keywords if k.contains and k.keyword in text), None)
        if rule is not None:
            if rule.action:
                return self._run_action(rule.action, user_id, content)
            if rule.text:
                return [Reply(rule.text, rule.buttons[:13])]

        # 5. どれにも当てはまらないときは返信しない（本人が1対1で返すため）
        return []

    def _feedback_reply(self, user_id: str, raw_text: str, name_of, event_id: str,
                        content: Content) -> list[Reply]:
        self.state.clear(user_id)
        name = clean_display_name(name_of(user_id) or "") if name_of is not None else ""
        try:
            return [Reply(t) for t in self.feedback.handle(user_id, raw_text, content, name, event_id)]
        except Exception:  # noqa: BLE001 - 記録できないときは返さない（二重に返さないため）
            log.exception("感想の処理中にエラーが起きました")
            return []

    def _run_action(self, action: str, user_id: str, content: Content) -> list[Reply]:
        if action == "おみくじ":
            try:
                with self._diagnosis_lock:
                    self._end_session(user_id)  # 診断の途中でも、おみくじを優先する
            except Exception:  # noqa: BLE001 - 進行状況が消せなくても、おみくじは出す
                log.exception("診断の進行状況を消せませんでした")
            return self._omikuji_start(user_id, content)
        # 診断
        self.state.clear(user_id)
        try:
            with self._diagnosis_lock:
                return self._diagnosis_start(user_id)
        except Exception:  # noqa: BLE001
            log.exception("診断の処理中にエラーが起きました")
            return [Reply(content.text("診断_エラー"))]

    # ---- 機能1：月夜おみくじ ----
    def _omikuji_numbers(self, content: Content) -> list[str]:
        return [str(n) for n in sorted(content.omikuji)][:13]  # LINEのボタンは最大13個

    def _omikuji_start(self, user_id: str, content: Content) -> list[Reply]:
        self.state.set(user_id, OMIKUJI_MODE, OMIKUJI_WAIT_SECONDS)
        return [Reply(content.text("おみくじ_番号の案内"), self._omikuji_numbers(content))]

    def _omikuji_answer(self, user_id: str, text: str, content: Content) -> list[Reply] | None:
        number = parse_number(text)
        if number is None:
            # 数字以外が来たら、おみくじは終わったものとして扱う
            self.state.clear(user_id)
            return None
        entry = content.omikuji.get(number)
        if entry is None:
            return [Reply(content.text("おみくじ_番号が範囲外"), self._omikuji_numbers(content))]

        self.state.clear(user_id)
        heading = (
            content.text("おみくじ_結果の見出し")
            .replace("{番号}", str(entry.number))
            .replace("{結果名}", entry.name)
        )
        parts = [p for p in (heading, entry.body, entry.bridge) if p.strip()]
        return [Reply("\n\n".join(parts))]

    # ---- 機能2：簡易・彼の本音診断の受付 ----
    def _active_session(self, user_id: str) -> Session | None:
        session = self.records.get_session(user_id)
        if session is None:
            return None
        if now_jst() - session.updated_at > timedelta(hours=DIAGNOSIS_SESSION_HOURS):
            self.records.delete_session(user_id)
            return None
        return session

    def _end_session(self, user_id: str) -> None:
        if self.records.get_session(user_id) is not None:
            self.records.delete_session(user_id)

    def _closed_reply(self, user_id: str, content: Content) -> list[Reply] | None:
        """受付できない理由があれば、その文面を返す。受付できるなら None。"""
        if not is_open(content.setting("診断の受付", "停止")):
            return [Reply(content.text("診断_受付停止中"))]
        receipts = self.records.list_receipts()
        # 新しい型や添削を「自分だけ」で試している間は、ご自分のLINEからは何度でも申し込める
        testing = any(content.setting(key) == "自分だけ" and content.enabled_for(key, user_id)
                      for key in ("新しい鑑定書の型", "鑑定書の添削"))
        if not testing and any(r.user_id == user_id for r in receipts):
            return [Reply(content.text("診断_受付済み"))]
        if len(receipts) >= parse_limit(content.setting("診断の受付上限", "0")):
            return [Reply(content.text("診断_締め切り"))]
        return None

    def _question_reply(self, content: Content, index: int) -> Reply:
        q = content.questions[index]
        return Reply(q.text, q.choices[:13])

    def _diagnosis_start(self, user_id: str) -> list[Reply]:
        content = self.store.get(max_age=SETTINGS_MAX_AGE)
        self._end_session(user_id)
        closed = self._closed_reply(user_id, content)
        if closed:
            return closed
        if not content.questions:
            log.error("「診断質問」タブに質問がありません")
            return [Reply(content.text("診断_受付停止中"))]
        self.records.save_session(user_id, Session(next_index=0, answers=[]))
        replies = [Reply(content.text("診断_はじめの案内"))] if content.text("診断_はじめの案内") else []
        return replies + [self._question_reply(content, 0)]

    def _diagnosis_answer(self, user_id: str, text: str, raw_text: str, session: Session,
                          content: Content) -> list[Reply]:
        if text == normalize(content.setting("診断の中断キーワード", "やめる")):
            self.records.delete_session(user_id)
            return [Reply(content.text("診断_中断"))]

        answers = session.answers + [raw_text.strip()[:ANSWER_MAX_CHARS]]
        next_index = session.next_index + 1
        if next_index < len(content.questions):
            self.records.save_session(user_id, Session(next_index=next_index, answers=answers))
            return [self._question_reply(content, next_index)]
        return self._diagnosis_finish(user_id, answers)

    def _diagnosis_finish(self, user_id: str, answers: list[str]) -> list[Reply]:
        content = self.store.get(max_age=SETTINGS_MAX_AGE)
        closed = self._closed_reply(user_id, content)  # 答えている間に上限に達した場合など
        if closed:
            self.records.delete_session(user_id)
            return closed
        labels = [q.label for q in content.questions]
        replies = self._register(user_id, answers, labels, [q.text for q in content.questions], content)
        self.records.delete_session(user_id)
        return replies

    # ---- 糸よみアプリからの申し込み ----
    def _itoyomi_apply(self, user_id: str, raw_text: str, name_of, content: Content) -> list[Reply]:
        if ITOYOMI_SAMPLE_MARK in raw_text:
            return [Reply(content.text("糸よみ_見本のまま") or ITOYOMI_SAMPLE_TEXT)]
        name = ""
        if name_of is not None:
            try:
                name = name_of(user_id) or ""
            except Exception:  # noqa: BLE001 - 名前が取れなくても受け付ける
                name = ""
        answers = itoyomi_answers(parse_itoyomi(raw_text), name)
        self.state.clear(user_id)
        try:
            with self._diagnosis_lock:
                self._end_session(user_id)  # 質問の途中だった場合は、申し込み文を優先する
                content = self.store.get(max_age=SETTINGS_MAX_AGE)
                closed = self._closed_reply(user_id, content)
                if closed:
                    return closed
                return self._register(user_id, answers, ITOYOMI_LABELS, ITOYOMI_QUESTIONS, content)
        except Exception:  # noqa: BLE001
            log.exception("糸よみの申し込みの処理中にエラーが起きました")
            return [Reply(content.text("診断_エラー"))]

    def _register(self, user_id: str, answers: list[str], labels: list[str], questions: list[str],
                  content: Content) -> list[Reply]:
        """受付番号を決めて記録し、Notion・鑑定書づくりに渡す。呼ぶ側で _diagnosis_lock を持つこと。"""
        receipts = self.records.list_receipts()
        number = max((r.number for r in receipts), default=0) + 1
        at = now_jst()
        self.records.append_receipt(number, user_id, answers, at, labels)
        if self.on_receipt is not None:
            try:
                self.on_receipt(number, user_id, answers, labels, questions, at)
            except Exception:  # noqa: BLE001 - Notion側の不調で受付を失敗扱いにしない
                log.exception("受付後の処理（Notionなど）でエラーが起きました")

        done = content.text("診断_受付完了").replace("{受付番号}", str(number))
        replies = [Reply(done)]
        if content.text("診断_返信の目安"):
            replies.append(Reply(content.text("診断_返信の目安")))
        return replies
