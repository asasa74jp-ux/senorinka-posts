"""運用者向けの「接続チェック」ページ（/status）の中身。

ブラウザで開くだけで、環境変数とGoogleスプレッドシートの接続状態を日本語で確認できる。
鍵の値そのものは決して表示しない（「入っているか」と、公開しても問題のない情報だけ）。
"""

from __future__ import annotations

import json
import re
import os

REQUIRED = [
    "LINE_CHANNEL_SECRET",
    "LINE_CHANNEL_ACCESS_TOKEN",
    "SPREADSHEET_ID",
    "GOOGLE_SERVICE_ACCOUNT_JSON",
]
WATCH_WORDS = ("LINE", "CHANNEL", "TOKEN", "SECRET", "SPREAD", "SHEET", "GOOGLE", "SERVICE", "JSON")


def _api_error_message(exc) -> tuple[int | None, str]:
    response = getattr(exc, "response", None)
    status = getattr(response, "status_code", None)
    message = ""
    try:
        message = response.json()["error"]["message"]
    except Exception:  # noqa: BLE001
        message = str(exc)
    return status, message[:300]


def diagnose(source, notion=None, line_config=None, callback_url: str = "",
             channel_secret: str | None = None, http=None, kantei=None) -> list[str]:
    lines = ["■ 接続チェック", ""]
    ok = True

    # 1. 環境変数
    lines.append("【1】Renderの環境変数")
    for name in REQUIRED:
        value = os.environ.get(name, "")
        if value.strip():
            lines.append(f"  OK　{name}：入っています")
        else:
            ok = False
            lines.append(f"  ×　{name}：見つかりません（名前の打ち間違い、または値が空）")
    similar = sorted(
        k for k in os.environ
        if k not in REQUIRED and any(w in k.upper() for w in WATCH_WORDS)
        and not k.startswith(("RENDER", "PYTHON", "GUNICORN", "KUBERNETES", "NOTION_", "ANTHROPIC"))
    )
    sid = os.environ.get("SPREADSHEET_ID", "")
    if sid.strip():
        shown = sid.strip()
        if len(shown) >= 20:
            lines.append(f"  　SPREADSHEET_ID の中身：{shown[:4]}…{shown[-4:]}（{len(shown)}文字）"
                         "　← シートのURLの /d/ と /edit の間と、最初と最後の4文字・文字数が同じか見比べてください")
        else:
            ok = False
            lines.append(f"  ×　SPREADSHEET_ID が短すぎます（{len(shown)}文字。ふつうは40文字ほど）。貼り直してください")
        if sid != shown:
            ok = False
            lines.append("  ×　SPREADSHEET_ID の前後に空白や改行が入っています。貼り直してください")
        if any(x in shown for x in ("/", "http", "edit", " ", "#")):
            ok = False
            lines.append("  ×　SPREADSHEET_ID にURLの一部が混じっています。/d/ と /edit の間だけを入れてください")
    if similar:
        lines.append("  ※ 似た名前の環境変数があります（打ち間違いかもしれません）：" + "、".join(similar))
    lines.append("")

    # 2. Googleの鍵（JSON）
    lines.append("【2】Googleの鍵（GOOGLE_SERVICE_ACCOUNT_JSON）")
    raw = os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON", "").strip()
    email = ""
    if not raw:
        lines.append("  ×　入っていません")
        ok = False
    else:
        try:
            info = json.loads(raw)
            email = info.get("client_email", "")
            if not email or "private_key" not in info:
                raise ValueError
            lines.append("  OK　鍵の形は正しいです")
            lines.append(f"  Botのメールアドレス：{email}")
            lines.append("  （スプレッドシートの「共有」に、このアドレスが「編集者」で入っている必要があります）")
        except ValueError:
            ok = False
            lines.append("  ×　鍵の形が正しくありません。JSONファイルの中身を、最初の { から最後の } まで")
            lines.append("     まるごと貼り直してください（途中で切れている・余分な文字が付いている可能性）")
    lines.append("")

    # 3. スプレッドシート
    lines.append("【3】スプレッドシートとの接続")
    if source is None:
        lines.append("  ×　SPREADSHEET_ID か GOOGLE_SERVICE_ACCOUNT_JSON が無いため、シートを見に行っていません")
        lines.append("     （いまは仮文で動いています）")
        ok = False
    elif email:
        try:
            import gspread

            source._spreadsheet = None  # つなぎ直して、足りないタブも作る
            spreadsheet = source.spreadsheet
            titles = [ws.title for ws in spreadsheet.worksheets()]
            lines.append(f"  OK　シート「{spreadsheet.title}」につながりました")
            lines.append("  タブ：" + "、".join(titles))
        except gspread.SpreadsheetNotFound:
            ok = False
            lines.append("  ×　シートが見つかりません。次のどちらかです：")
            lines.append(f"     ・シートの「共有」に {email} が入っていない")
            lines.append("     ・SPREADSHEET_ID が違う（URLの /d/ と /edit の間の文字列だけを入れる）")
        except gspread.exceptions.APIError as exc:
            ok = False
            status, message = _api_error_message(exc)
            lines.append(f"  ×　Googleからエラーが返りました（{status}）")
            lower = message.lower()
            if "has not been used" in lower or "disabled" in lower:
                lines.append("     → Google Sheets API が有効になっていません。")
                lines.append("       Google Cloud で、鍵を作ったのと同じプロジェクトを選び、")
                lines.append("       「APIとサービス」→「ライブラリ」→ Google Sheets API →「有効にする」")
            elif status == 403:
                lines.append(f"     → シートの「共有」に {email} を「編集者」で追加してください")
            elif status == 404:
                lines.append("     → SPREADSHEET_ID が違う可能性があります")
            lines.append(f"     （Googleのメッセージ：{message}）")
        except Exception as exc:  # noqa: BLE001
            ok = False
            lines.append(f"  ×　接続できませんでした：{type(exc).__name__}")
    lines.append("")

    # 4. Notion（任意）
    lines.append("【4】Notion（無料鑑定 受付データベース）")
    if notion is None:
        has_token = bool(os.environ.get("NOTION_TOKEN", "").strip())
        has_db = bool(os.environ.get("NOTION_DATABASE_ID", "").strip())
        if not has_token and not has_db:
            lines.append("  －　未設定です（Notionには追加せず、スプレッドシートだけに保存します）")
        else:
            ok = False
            missing = "NOTION_TOKEN" if not has_token else "NOTION_DATABASE_ID"
            lines.append(f"  ×　{missing} が見つかりません（名前の打ち間違い、または値が空）")
    else:
        try:
            db = notion.fetch_database()
            title = "".join(t.get("plain_text", "") for t in db.get("title", []))
            lines.append(f"  OK　データベース「{title}」につながりました")
            notion._schema = db.get("properties", {})
        except Exception as exc:  # noqa: BLE001
            ok = False
            status = getattr(getattr(exc, "response", None), "status_code", None)
            lines.append(f"  ×　Notionにつながりません（{status or type(exc).__name__}）")
            if status == 401:
                lines.append("     → NOTION_TOKEN が違います。インテグレーションの鍵を貼り直してください")
            elif status in (403, 404):
                lines.append("     → データベースがBotに共有されていません。データベース右上の「…」→")
                lines.append("       「接続」（コネクト）から、作ったインテグレーションを追加してください。")
                lines.append("       NOTION_DATABASE_ID が違う可能性もあります")
    lines.append("")

    # 5. LINE
    lines.append("【5】LINE（テスト用／本番のどちらにつながっているか）")
    line_ok = _check_line(lines, line_config, callback_url, channel_secret, http)
    ok = ok and line_ok
    lines.append("")

    # 6. 鑑定書の自動作成
    lines.append("【6】鑑定書の自動作成（Claude）")
    if not os.environ.get("ANTHROPIC_API_KEY", "").strip():
        lines.append("  －　ANTHROPIC_API_KEY が入っていないので、自動作成はお休み中です（申し込みの受付・送付は動きます）")
    elif kantei is None:
        lines.append("  －　Notionがつながっていないので、自動作成はお休み中です")
    else:
        try:
            files = kantei.recipe.get(max_age=0)
            lines.append(f"  OK　Notionのレシピ「せのりんかBot 鑑定書レシピ」を読めました（{len(files)}ファイル）")
            content = kantei.content() if getattr(kantei, "content", None) else None
            if content:
                mode = content.setting("新しい鑑定書の型", "停止")
                owner = "登録済み" if content.owner_id else "未登録"
                lines.append(f"  　糸よみ版の型：{mode}／感想のお礼カード：{content.setting('感想のお礼カード', '停止')}"
                             f"／自分のLINEユーザーID：{owner}")
                if mode != "停止":
                    kantei.recipe.get_itoyomi(max_age=0)
                    lines.append("  OK　Notionのレシピ「糸よみ版」を読めました")
                edit_mode = content.setting("鑑定書の添削", "停止")
                lines.append(f"  　鑑定書の添削：{edit_mode}")
                if edit_mode != "停止":
                    kantei.recipe.get_tensaku(max_age=0)
                    lines.append("  OK　Notionの「鑑定書添削ルール」を読めました")
            lines.append("  　申し込みが来ると、数分で鑑定書がNotionに入ります（対応状況は「鑑定文作成中」）")
        except Exception as exc:  # noqa: BLE001
            ok = False
            lines.append(f"  ×　レシピを読めません：{exc}")
            lines.append("     → Notionでページ「せのりんかBot 鑑定書レシピ」を開き、右上の「…」→「接続」から")
            lines.append("       「せのりんかLINE Bot」を追加してください")
    lines.append("")

    lines.insert(1, "結果：すべてOKです" if ok else "結果：×の項目を直してください（直したら、このページを開き直すだけでOK）")
    return lines


def _check_line(lines: list[str], line_config, callback_url: str,
                channel_secret: str | None = None, http=None) -> bool:
    from . import activity

    ok = True
    if line_config is None:
        lines.append("  －　確認していません")
        return True
    if not getattr(line_config, "access_token", ""):
        lines.append("  ×　LINE_CHANNEL_ACCESS_TOKEN が入っていません")
        return False
    try:
        from linebot.v3.messaging import ApiClient, MessagingApi

        with ApiClient(line_config) as client:
            api = MessagingApi(client)
            info = api.get_bot_info()
            lines.append(f"  OK　アクセストークンは「{info.display_name}」（{info.basic_id}）のものです")
            lines.append("     ※ テスト中は「せのりんか（テスト）」になっているはずです")
            if channel_secret is not None:
                ok = _check_secret(lines, line_config.access_token, channel_secret, http) and ok
            hook = api.get_webhook_endpoint()
            if hook.endpoint == callback_url:
                lines.append(f"  OK　Webhook URL：{hook.endpoint}")
            else:
                ok = False
                lines.append(f"  ×　Webhook URL が違います：{hook.endpoint or '（未登録）'}")
                lines.append(f"     → LINE Developers の「Messaging API設定」で {callback_url} にしてください")
            if hook.active:
                lines.append("  OK　「Webhookの利用」はオンです")
            else:
                ok = False
                lines.append("  ×　「Webhookの利用」がオフです → LINE Developers の「Messaging API設定」でオンに")
    except Exception as exc:  # noqa: BLE001
        ok = False
        status = getattr(exc, "status", None)
        if status == 401:
            lines.append("  ×　LINE_CHANNEL_ACCESS_TOKEN が正しくありません（401）。")
            lines.append("     → LINE Developers の「Messaging API設定」の一番下で、チャネルアクセストークン（長期）を")
            lines.append("       発行し直して、Renderに貼り直してください")
        else:
            lines.append(f"  ×　LINEに問い合わせできませんでした（{status or type(exc).__name__}）")

    counts, last = activity.snapshot()
    lines.append(f"  　Botが起動してから：LINEから受信 {counts.get('受信', 0)}件／署名エラー {counts.get('署名エラー', 0)}件"
                 f"／返信成功 {counts.get('返信成功', 0)}件／返信エラー {counts.get('返信エラー', 0)}件")
    for kind in ("受信", "署名エラー", "返信成功", "返信エラー"):
        if kind in last:
            lines.append(f"     最後の{kind}：{last[kind]}")
    if counts.get("署名エラー"):
        ok = False
        lines.append("  ×　署名エラーがあります → LINE_CHANNEL_SECRET が、テスト用チャネルの")
        lines.append("     「チャネル基本設定」にあるチャネルシークレットと違います。貼り直してください")
    if counts.get("返信エラー"):
        ok = False
        lines.append("  ×　返信エラーがあります → アクセストークンが、メッセージを受けたチャネルのものと違う可能性")
    if counts.get("受信", 0) == 0:
        lines.append("  　（まだLINEから何も届いていません。スマホから送ったのに0件なら、Webhookの設定を確認）")
    return ok


def _check_secret(lines: list[str], access_token: str, secret: str, http=None) -> bool:
    """チャネルシークレットが、アクセストークンと同じチャネルのものかを確かめる（値は表示しない）。"""
    if not secret:
        lines.append("  ×　LINE_CHANNEL_SECRET が入っていません")
        return False
    shape = "32文字の英数字" if re.fullmatch(r"[0-9a-f]{32}", secret) else f"{len(secret)}文字（ふつうは32文字の英数字です）"
    if http is None:
        import requests as http
    try:
        r = http.post("https://api.line.me/v2/oauth/verify", data={"access_token": access_token}, timeout=10)
        channel_id = str(r.json().get("client_id", "")) if r.status_code == 200 else ""
        if not channel_id:
            lines.append(f"  －　チャネルシークレットの照合ができませんでした（{r.status_code}）")
            return True
        r = http.post("https://api.line.me/oauth2/v3/token", timeout=10, data={
            "grant_type": "client_credentials", "client_id": channel_id, "client_secret": secret})
    except Exception as exc:  # noqa: BLE001
        lines.append(f"  －　チャネルシークレットの照合ができませんでした（{type(exc).__name__}）")
        return True
    if r.status_code == 200:
        lines.append(f"  OK　チャネルシークレット（{shape}）は、アクセストークンと同じチャネルのものです")
        return True
    lines.append(f"  ×　チャネルシークレット（{shape}）が、アクセストークンのチャネルと合っていません")
    lines.append("     → LINE Developers で上と同じチャネルを開き、「チャネル基本設定」タブの")
    lines.append("       「チャネルシークレット」（32文字）をコピーして、Renderの LINE_CHANNEL_SECRET に貼り直してください")
    lines.append("       （「発行」ボタンは押さないでください）")
    return False
