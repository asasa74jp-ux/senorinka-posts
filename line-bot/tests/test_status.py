import json

import gspread

from bot.status import diagnose


class Src:
    def __init__(self, exc=None):
        self.exc = exc
        self._spreadsheet = None

    @property
    def spreadsheet(self):
        if self.exc:
            raise self.exc

        class WS:
            def __init__(self, t):
                self.title = t

        class SS:
            title = "せのりんかBot 文面"

            def worksheets(self):
                return [WS("設定"), WS("おみくじ")]

        return SS()


KEY = json.dumps({"client_email": "line-bot@p.iam.gserviceaccount.com", "private_key": "SECRETVALUE"})


def setenv(monkeypatch, **env):
    for k in ["LINE_CHANNEL_SECRET", "LINE_CHANNEL_ACCESS_TOKEN", "SPREADSHEET_ID", "GOOGLE_SERVICE_ACCOUNT_JSON"]:
        monkeypatch.delenv(k, raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)


def test_all_ok_and_no_secret_shown(monkeypatch):
    setenv(monkeypatch, LINE_CHANNEL_SECRET="s1", LINE_CHANNEL_ACCESS_TOKEN="t1",
           SPREADSHEET_ID="1AbCsheetidsheetidsheetidsheetidsheetidXyZ9", GOOGLE_SERVICE_ACCOUNT_JSON=KEY)
    text = "\n".join(diagnose(Src()))
    assert "結果：すべてOK" in text and "タブ：設定、おみくじ" in text
    for secret in ("SECRETVALUE", "s1", "t1", "sheetidsheet"):
        assert f"：{secret}" not in text and secret not in text.replace("せのりんか", "")


def test_typo_name_detected(monkeypatch):
    setenv(monkeypatch, LINE_CHANNEL_SECRET="s", LINE_CHANNEL_ACCESS_TOKEN="t",
           SPREADSHEET_ID="x", GOOGLE_SERVICE_ACCOUNT_JSON=KEY, SPREADSHEETID="x")
    monkeypatch.delenv("SPREADSHEET_ID")
    text = "\n".join(diagnose(None))
    assert "×　SPREADSHEET_ID" in text and "SPREADSHEETID" in text


def test_broken_json(monkeypatch):
    setenv(monkeypatch, GOOGLE_SERVICE_ACCOUNT_JSON='{"client_email": "a"')
    assert "鍵の形が正しくありません" in "\n".join(diagnose(Src()))


def test_not_shared(monkeypatch):
    setenv(monkeypatch, LINE_CHANNEL_SECRET="s", LINE_CHANNEL_ACCESS_TOKEN="t",
           SPREADSHEET_ID="x", GOOGLE_SERVICE_ACCOUNT_JSON=KEY)
    text = "\n".join(diagnose(Src(gspread.SpreadsheetNotFound())))
    assert "line-bot@p.iam.gserviceaccount.com が入っていない" in text


def test_platform_variables_not_reported_as_typos(monkeypatch):
    setenv(monkeypatch, KUBERNETES_SERVICE_HOST="10.0.0.1")
    assert "KUBERNETES" not in "\n".join(diagnose(None))


def test_spreadsheet_id_masked_and_url_detected(monkeypatch):
    setenv(monkeypatch, SPREADSHEET_ID="https://docs.google.com/spreadsheets/d/1AbCdefghijklmnopqrstuvwxyz0123456789ABCDEFG/edit")
    text = "\n".join(diagnose(None))
    assert "URLの一部が混じっています" in text
    setenv(monkeypatch, SPREADSHEET_ID="1AbCdefghijklmnopqrstuvwxyz0123456789ABCDEFG")
    text = "\n".join(diagnose(None))
    assert "1AbC…DEFG（44文字）" in text and "混じって" not in text
    assert "defghijklmnop" not in text


def test_notion_variables_not_reported_as_typos(monkeypatch):
    setenv(monkeypatch, NOTION_TOKEN="x", NOTION_DATABASE_ID="y")
    similar = [l for l in diagnose(None) if "似た名前" in l]
    assert not any("NOTION_" in l for l in similar)


def test_line_check(monkeypatch):
    from types import SimpleNamespace

    import linebot.v3.messaging as m
    from bot import activity
    from bot.status import _check_line

    class FakeApi:
        def __init__(self, client):
            pass

        def get_bot_info(self):
            return SimpleNamespace(display_name="せのりんか（テスト）", basic_id="@123abc")

        def get_webhook_endpoint(self):
            return SimpleNamespace(endpoint="https://x.onrender.com/callback", active=False)

    monkeypatch.setattr(m, "MessagingApi", FakeApi)
    activity.record("受信")
    activity.record("署名エラー")
    lines = []
    ok = _check_line(lines, m.Configuration(access_token="t"), "https://x.onrender.com/callback")
    text = "\n".join(lines)
    assert not ok
    assert "せのりんか（テスト）" in text and "OK　Webhook URL" in text
    assert "「Webhookの利用」がオフ" in text and "LINE_CHANNEL_SECRET が" in text


def test_line_check_bad_token(monkeypatch):
    import linebot.v3.messaging as m
    from bot.status import _check_line

    class FakeApi:
        def __init__(self, client):
            pass

        def get_bot_info(self):
            raise m.ApiException(status=401)

    monkeypatch.setattr(m, "MessagingApi", FakeApi)
    lines = []
    assert not _check_line(lines, m.Configuration(access_token="t"), "u")
    assert "正しくありません（401）" in "\n".join(lines)


class _Resp:
    def __init__(self, code, body=None):
        self.status_code, self._body = code, body or {}

    def json(self):
        return self._body


class _Http:
    def __init__(self, token_code):
        self.token_code = token_code

    def post(self, url, data=None, timeout=None):
        if url.endswith("/v2/oauth/verify"):
            return _Resp(200, {"client_id": "2000000000"})
        assert data["client_id"] == "2000000000"
        return _Resp(self.token_code)


def test_secret_matches_token_channel():
    from bot.status import _check_secret
    lines = []
    assert _check_secret(lines, "t", "0123456789abcdef0123456789abcdef", _Http(200))
    text = "\n".join(lines)
    assert "同じチャネル" in text and "0123456789abcdef" not in text


def test_secret_from_other_channel_is_flagged():
    from bot.status import _check_secret
    lines = []
    assert not _check_secret(lines, "t", "fedcba9876543210fedcba9876543210", _Http(400))
    text = "\n".join(lines)
    assert "合っていません" in text and "fedcba" not in text
