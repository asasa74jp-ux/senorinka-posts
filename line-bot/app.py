"""せのりんか公式LINE 自動返信Bot（Webサーバーの入口）。

LINEからのWebhookを /callback で受け取り、bot/router.py が決めた返信を送ります。
文面はコードではなく Googleスプレッドシート（未設定なら content/default_content.json）で管理します。
"""

from __future__ import annotations

import logging
import os
import threading
import uuid

from flask import Flask, abort, request
from linebot.v3 import WebhookHandler
from linebot.v3.exceptions import InvalidSignatureError
from linebot.v3.messaging import (
    ApiClient,
    Configuration,
    MessageAction,
    MessagingApi,
    QuickReply,
    QuickReplyItem,
    PushMessageRequest,
    ReplyMessageRequest,
    TextMessage,
)
from linebot.v3.webhooks import FollowEvent, MessageEvent, PostbackEvent, TextMessageContent

from bot import activity
from bot.content import ContentStore, JsonSource, load_default_tables
from bot.feedback import Feedback
from bot.records import MemoryRecords
from bot.router import Reply, Router

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("senorinka-bot")


def build_store_and_records():
    cache_seconds = int(os.environ.get("CONTENT_CACHE_SECONDS", "300"))
    spreadsheet_id = os.environ.get("SPREADSHEET_ID", "").strip()
    sa_json = os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON", "").strip()
    if spreadsheet_id and sa_json:
        from bot.records import SheetRecords
        from bot.sheets import SheetSource

        source = SheetSource(spreadsheet_id, sa_json, list(load_default_tables().keys()))
        log.info("文面・受付記録はGoogleスプレッドシートを使います")
        return ContentStore(source, cache_seconds), SheetRecords(source), source
    log.warning("SPREADSHEET_ID が未設定のため、仮文で動きます（受付記録はメモリのみ・再起動で消えます）")
    return ContentStore(JsonSource(), cache_seconds), MemoryRecords(), None


app = Flask(__name__)
store, records, sheet_source = build_store_and_records()
store.get()  # 起動時に一度読み込む（シートの足りないタブもここで自動作成される）
notion_sink = None
if os.environ.get("NOTION_TOKEN", "").strip() and os.environ.get("NOTION_DATABASE_ID", "").strip():
    from bot.notion import NotionSink

    notion_sink = NotionSink(os.environ["NOTION_TOKEN"].strip(), os.environ["NOTION_DATABASE_ID"])
    log.info("受付の完了をNotionにも追加します")
# 鑑定書の自動作成（Claudeの鍵 ANTHROPIC_API_KEY があるときだけ）
kantei_writer = None
if notion_sink and os.environ.get("ANTHROPIC_API_KEY", "").strip():
    from bot.kantei import KanteiWriter

    # 糸よみ版の型を使う方（シートの「新しい鑑定書の型」＝自分だけ／全員／停止）
    kantei_writer = KanteiWriter(
        notion_sink, new_style=lambda uid: store.get(max_age=30).enabled_for("新しい鑑定書の型", uid),
        # 添削を通す方（シートの「鑑定書の添削」＝自分だけ／全員／停止）
        use_tensaku=lambda uid: store.get(max_age=30).enabled_for("鑑定書の添削", uid))
    kantei_writer.content = lambda: store.get(max_age=0)


def on_receipt(*args) -> None:
    notion_sink.add_in_background(*args, after=kantei_writer.write if kantei_writer else None)


def notify_owner(message: str) -> None:
    """せのりんかさん自身のLINEに知らせる（「設定」の「自分のLINEユーザーID」あて）。"""
    owner = store.get().owner_id
    if not owner:
        log.warning("「自分のLINEユーザーID」が空なので、お知らせを送れません")
        return

    def run() -> None:
        try:
            push_texts(owner, [message], str(uuid.uuid4()))
        except Exception:  # noqa: BLE001
            log.exception("お知らせを送れませんでした")

    threading.Thread(target=run, daemon=True).start()


router = Router(store, records=records, on_receipt=on_receipt if notion_sink else None,
                feedback=Feedback(records, notion_sink.reading_sent if notion_sink else None, notify_owner))

channel_secret = os.environ.get("LINE_CHANNEL_SECRET", "").strip()
access_token = os.environ.get("LINE_CHANNEL_ACCESS_TOKEN", "").strip()
if not channel_secret or not access_token:
    log.warning("LINE_CHANNEL_SECRET / LINE_CHANNEL_ACCESS_TOKEN が未設定です")
handler = WebhookHandler(channel_secret or "unset")
line_config = Configuration(access_token=access_token)


def to_line_message(reply: Reply) -> TextMessage:
    quick = None
    if reply.quick_replies:
        quick = QuickReply(
            items=[
                QuickReplyItem(action=MessageAction(label=label[:20], text=label))
                for label in reply.quick_replies
            ]
        )
    return TextMessage(text=reply.text[:5000], quickReply=quick)


def send_replies(reply_token: str, replies: list[Reply]) -> None:
    messages = [to_line_message(r) for r in replies if r.text.strip()][:5]  # 1回の返信は最大5通
    if not messages:
        return
    try:
        with ApiClient(line_config) as api_client:
            MessagingApi(api_client).reply_message(
                ReplyMessageRequest(replyToken=reply_token, messages=messages)
            )
    except Exception as exc:
        activity.record("返信エラー", str(getattr(exc, "status", "") or type(exc).__name__))
        raise
    activity.record("返信成功")


def push_texts(user_id: str, texts: list[str], retry_key: str) -> None:
    with ApiClient(line_config) as api_client:
        MessagingApi(api_client).push_message(
            PushMessageRequest(to=user_id, messages=[TextMessage(text=t) for t in texts]),
            x_line_retry_key=retry_key)


def push_messages(user_id: str, messages: list, retry_key: str) -> None:
    with ApiClient(line_config) as api_client:
        MessagingApi(api_client).push_message(
            PushMessageRequest(to=user_id, messages=messages), x_line_retry_key=retry_key)


delivery = None
approval = None
if notion_sink and access_token:
    from bot.delivery import Delivery

    delivery = Delivery(notion_sink, push_texts)
    if kantei_writer:  # できた鑑定書を自分のLINEに届けて、ボタン1つで送れるようにする
        from bot.approve import Approval

        approval = Approval(store, delivery, push_messages)
        kantei_writer.on_done = approval.notify
    interval = int(os.environ.get("DELIVERY_CHECK_SECONDS", "60"))
    if interval > 0:
        delivery.start(interval)
        if kantei_writer:  # 再起動などで作成が途中で止まった受付を、自動で作り直す
            from bot import recover

            recover.start(kantei_writer)


@app.get("/health")
def health():
    """Renderの稼働確認・スリープ防止用。"""
    return "ok"


@app.get("/status")
def status():
    """運用者向けの接続チェック。鍵の値は表示しない。"""
    from bot.status import diagnose

    lines = diagnose(sheet_source, notion_sink, line_config,
                     request.host_url.replace("http://", "https://") + "callback",
                     channel_secret=channel_secret, kantei=kantei_writer)
    if lines[1].startswith("結果：すべてOK"):
        store.refresh()  # 直った直後にすぐ文面を読み直す
    return "\n".join(lines), 200, {"Content-Type": "text/plain; charset=utf-8",
                                   "Cache-Control": "no-store"}


@app.post("/callback")
def callback():
    signature = request.headers.get("X-Line-Signature", "")
    body = request.get_data(as_text=True)
    activity.record("受信")
    try:
        handler.handle(body, signature)
    except InvalidSignatureError:
        activity.record("署名エラー")
        log.warning("署名が一致しないリクエストを拒否しました")
        abort(400)
    return "OK"


@handler.add(MessageEvent, message=TextMessageContent)
def on_text(event: MessageEvent) -> None:
    user_id = getattr(event.source, "user_id", None) or "unknown"
    try:
        replies = router.handle_text(user_id, event.message.text, name_of=display_name,
                                     event_id=getattr(event, "webhook_event_id", "") or "")
        send_replies(event.reply_token, replies)
    except Exception:  # noqa: BLE001 - 1件の失敗でサーバーを落とさない
        log.exception("メッセージの処理中にエラーが起きました")


def display_name(user_id: str) -> str:
    """あいさつで呼びかけるためのLINEの表示名。取れなければ空（「お客様」になる）。"""
    try:
        with ApiClient(line_config) as api_client:
            return MessagingApi(api_client).get_profile(user_id).display_name or ""
    except Exception:  # noqa: BLE001
        return ""


@handler.add(PostbackEvent)
def on_postback(event: PostbackEvent) -> None:
    if approval is None:
        return
    user_id = getattr(event.source, "user_id", None) or ""
    try:
        reply = approval.handle(user_id, event.postback.data or "")
        if reply:
            send_replies(event.reply_token, [Reply(reply)])
    except Exception:  # noqa: BLE001
        log.exception("ボタンの処理中にエラーが起きました")


@handler.add(FollowEvent)
def on_follow(event: FollowEvent) -> None:
    user_id = getattr(event.source, "user_id", None) or "unknown"
    try:
        send_replies(event.reply_token, router.handle_follow(user_id, display_name(user_id)))
    except Exception:  # noqa: BLE001
        log.exception("あいさつの送信中にエラーが起きました")


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "8000")), debug=False)
