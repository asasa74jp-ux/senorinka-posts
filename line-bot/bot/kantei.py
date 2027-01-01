"""無料鑑定の申し込みから、タロットの無料鑑定書を自動で作ってNotionに入れる。

作り方は、せのりんかさんの「タロット鑑定書生成プログラム」と同じ：
  カードを1枚引く → Claudeが各項目をJSONで書く → チェック（字数・呼び名・使わない言葉など）
  → 問題があれば最大2回作り直す → テンプレートに差し込む。
レシピ（指示文・お手本・テンプレート・FB・お客様の声）はコードに置かず、
Notionの非公開ページ「せのりんかBot 鑑定書レシピ」から読む（公開リポジトリに載せないため）。

できた鑑定書は、受付ページの見出し「✍️ 鑑定書（…）」の下に書き、対応状況を「鑑定文作成中」にする。
お客様へ送るのは、せのりんかさんが確認して「送付する」に変えたときだけ（bot/delivery.py）。
"""

from __future__ import annotations

import json
import logging
import re
import secrets
import threading
import time
import unicodedata

from .notion import API, TEXT_LIMIT

log = logging.getLogger(__name__)

MODEL = "claude-opus-5-5"
MAX_RETRIES = 2  # 最初の1回＋作り直し2回
RECIPE_TITLE = "せのりんかBot 鑑定書レシピ"
RECIPE_FILES = ["prompt.txt", "example.txt", "template.txt", "template_ongoing.txt", "cta.txt",
                "cta_ongoing.txt", "fb_rules.md", "free_reading_writing_rules.md", "client_voices.md"]
RECIPE_CACHE_SECONDS = 600

# ---- タロット（78枚） ----
MAJOR = ["愚者", "魔術師", "女教皇", "女帝", "皇帝", "教皇", "恋人", "戦車", "力", "隠者", "運命の輪",
         "正義", "吊るされた男", "死神", "節制", "悪魔", "塔", "星", "月", "太陽", "審判", "世界"]
SUITS = ["ワンド", "カップ", "ソード", "ペンタクル"]
RANKS = ["エース", "2", "3", "4", "5", "6", "7", "8", "9", "10", "ペイジ", "ナイト", "クイーン", "キング"]
DECK = MAJOR + [f"{s}の{r}" for s in SUITS for r in RANKS]
assert len(DECK) == 78


def draw_card() -> dict:
    return {"name": secrets.choice(DECK), "position": secrets.choice(["正位置", "逆位置"])}


# ---- 沈黙タイプ（名前と説明は一字一句変えない） ----
SILENCE_TYPES = [
    {"name": "充電の沈黙", "description": "気持ちが高ぶったあと、ひとりで熱を冷ます時間をとりやすいタイプです。"},
    {"name": "立ち止まりの沈黙", "description": "仕事や暮らしなど、自分の足もとが整わないと、恋に向き合いにくいタイプです。"},
    {"name": "迷いの沈黙", "description": "頭の中で、ふたりのことを考えつづけて、答えが出るまで黙りやすいタイプです。"},
    {"name": "殻の沈黙", "description": "気持ちがあふれると、内側にこもって自分を守りやすいタイプです。"},
]
SIGN_STARTS = [(1, 20, "みずがめ座"), (2, 19, "うお座"), (3, 21, "おひつじ座"), (4, 20, "おうし座"),
               (5, 21, "ふたご座"), (6, 22, "かに座"), (7, 23, "しし座"), (8, 23, "おとめ座"),
               (9, 23, "てんびん座"), (10, 24, "さそり座"), (11, 23, "いて座"), (12, 22, "やぎ座")]
SIGN_TO_SILENCE = {
    "おひつじ座": "充電の沈黙", "しし座": "充電の沈黙", "いて座": "充電の沈黙",
    "おうし座": "立ち止まりの沈黙", "おとめ座": "立ち止まりの沈黙", "やぎ座": "立ち止まりの沈黙",
    "ふたご座": "迷いの沈黙", "てんびん座": "迷いの沈黙", "みずがめ座": "迷いの沈黙",
    "かに座": "殻の沈黙", "さそり座": "殻の沈黙", "うお座": "殻の沈黙",
}
DAYS_IN_MONTH = [31, 29, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]


def zodiac_of(month: int, day: int) -> str:
    _, start, sign = SIGN_STARTS[month - 1]
    return sign if day >= start else SIGN_STARTS[(month + 10) % 12][2]


def silence_type_of(month: int | None, day: int | None) -> dict | None:
    if not month or not day or not (1 <= month <= 12) or not (1 <= day <= DAYS_IN_MONTH[month - 1]):
        return None
    sign = zodiac_of(month, day)
    name = SIGN_TO_SILENCE[sign]
    return {"sign": sign, **next(t for t in SILENCE_TYPES if t["name"] == name)}


def silence_paragraph(partner: str, silence: dict | None) -> str:
    if not silence:
        return ""
    return (f"{partner}の生年月日から星を視ると、{partner}の沈黙は「{silence['name']}」に近いように視えます。\n"
            f"{silence['description']}")


# ---- 回答の読み取り ----
def _nfkc(s: str) -> str:
    return unicodedata.normalize("NFKC", s or "").strip()


def parse_name(answer: str) -> str:
    """「あさみ　19850704、女」→「あさみ」。名前が取れなければ空。"""
    s = _nfkc(answer)
    s = re.sub(r"^(名前|お名前|氏名)\s*[:：は]?\s*", "", s)
    first = re.split(r"[\s、,/・:：()（）\d]|生年月日|性別|女性|男性", s, maxsplit=1)[0]
    first = re.sub(r"(さん|様|さま|くん|君|ちゃん)$", "", first)
    return first[:20]


def has_several_names(values: dict[str, str]) -> bool:
    """「まみ・はな・りく」のように、名前の欄に複数の名前が並んでいるか。"""
    me = next((v for k, v in values.items() if k.startswith("ご本人")), "") or ""
    head = re.split(r"\d|生年月日|性別|女性|男性", _nfkc(me), maxsplit=1)[0]
    return bool(re.search(r"[^\s・/&+、,]\s*[・/&+、,]\s*[^\s・/&+、,]", head))


def parse_month_day(answer: str) -> tuple[int | None, int | None]:
    s = _nfkc(answer)
    m = re.search(r"(?:19|20)\d{2}[^\d]{0,3}(\d{1,2})[^\d]{1,3}(\d{1,2})", s)
    if not m:
        m = re.search(r"(?:19|20)\d{2}(\d{2})(\d{2})", s)
    if not m:
        m = re.search(r"(\d{1,2})月(\d{1,2})日", s)
    if not m:
        return None, None
    return int(m.group(1)), int(m.group(2))


STOPPED_WORDS = ["元彼", "元カレ", "元恋人", "元夫", "元旦那", "別れ", "復縁", "片思い", "片想い", "音信不通", "未読",
                 "既読無視", "既読スルー", "ブロック", "連絡が来な", "連絡がこな", "連絡がな", "連絡が途", "返事がな",
                 "返信がな", "曖昧", "フラれ", "振られ", "距離を置"]
ONGOING_WORDS = ["付き合って", "付き合い中", "交際中", "交際して", "結婚", "夫婦", "事実婚", "同棲", "婚約", "旦那", "夫が", "妻が"]
SILENT_WORDS = ["未読", "既読無視", "既読スルー", "音信不通", "ブロック", "連絡が来な", "連絡がこな", "連絡がな",
                "連絡が途", "返事がな", "返事が来な", "返信がな", "返信が来な", "連絡を絶", "連絡が取れな"]


def guess_relation(text: str) -> str:
    """「止まっている恋」か「続いている関係」か（申し込みの文から推定。迷えば止まっている恋）。"""
    t = _nfkc(text)
    if any(w in t for w in STOPPED_WORDS):
        return "止まっている恋"
    if any(w in t for w in ONGOING_WORDS):
        return "続いている関係"
    return "止まっている恋"


def guess_silent(text: str) -> bool:
    t = _nfkc(text)
    return any(w in t for w in SILENT_WORDS)


def build_input(values: dict[str, str]) -> dict:
    """受付の回答（記録名→回答）から、鑑定書づくりに渡す情報を作る。"""
    def pick(prefix: str) -> str:
        return next((v for k, v in values.items() if k.startswith(prefix)), "") or ""

    me, partner_raw = pick("ご本人"), pick("お相手")
    consult, pain, wish = pick("現状"), pick("今一番"), pick("本当は")
    name = parse_name(me) or "お客"
    partner_name = parse_name(partner_raw)
    if partner_name == "彼":  # 糸よみの申し込み（お相手の名前は聞いていない）
        partner = "彼"
    else:
        partner = f"{partner_name}さん" if partner_name else "お相手さん"
    month, day = parse_month_day(partner_raw)
    whole = "\n".join([consult, pain, wish])
    return {
        "name": name, "partner": partner, "consult": consult, "pain": pain, "wish": wish,
        "relation": guess_relation(whole), "silent": guess_silent(whole),
        "partner_month": month, "partner_day": day,
    }


# ---- チェック（タロット鑑定書生成プログラムの checks.js と同じ考え方） ----
LENGTH_RANGE = (1400, 1700)
SHORT_CONSULT_CHARS = 250
SHORT_MIN = 1250
NG_WORDS = ["嫌われた", "冷められた", "気がします", "運命の相手", "絶対", "100%", "100％", "このままだと", "**", "＊",
            # 手書きの鑑定で守っている追加ルール
            "呪い", "悪縁", "手遅れ", "重すぎ", "——", "……"]
AI_FIELDS = ["situation", "empathy", "kokoroatari", "not_your_fault", "cold_reading",
             "card_meaning", "answer", "future", "cause", "advice", "encouragement"]
CTA_FIELDS = ["cta_reading", "cta_proposal"]
OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        **{k: ({"type": "array", "items": {"type": "string"}} if k == "kokoroatari" else {"type": "string"})
           for k in AI_FIELDS + CTA_FIELDS},
        "safety": {"type": "string"},
    },
    "required": AI_FIELDS + CTA_FIELDS + ["safety"],
    "additionalProperties": False,
}


def _norm(s: str) -> str:
    return re.sub(r"\s", "", s)


def count_chars(text: str) -> int:
    return len(_norm(text))


def ai_text(result: dict, fields=AI_FIELDS) -> str:
    out = []
    for k in fields:
        v = result.get(k) or ""
        out.append("\n".join(v) if isinstance(v, list) else str(v))
    return "\n".join(out)


NOT_HONORIFIC_AFTER = re.compile(r"^[子々相式態変]")
NOT_HONORIFIC_BEFORE = ["同", "模", "仕", "多", "異", "一", "有", "今", "外"]
ALLOWED_HONORIFICS = ["お客", "皆", "神", "仏", "相談者", "ご先祖"]


def check_name(text: str, name: str, partner: str) -> list[str]:
    problems = []
    if f"{name}様" not in text:
        problems.append(f"「{name}様」という呼びかけが一度も出てきません。")
    allowed = [w for w in [name, re.sub(r"(さん|くん|君|ちゃん|様)$", "", partner), *ALLOWED_HONORIFICS] if w]
    wrong = set()
    for i, ch in enumerate(text):
        if ch != "様":
            continue
        if NOT_HONORIFIC_AFTER.match(text[i + 1:]):
            continue
        before = text[:i]
        if any(before.endswith(w) for w in NOT_HONORIFIC_BEFORE + allowed):
            continue
        m = re.search(r"[^\s、。，．,.!！?？「」『』（）()・〜…]{1,8}$", before)
        wrong.add(f"{m.group(0) if m else ''}様")
    if wrong:
        problems.append(f"相談者名「{name}」と違う呼び方があります：{'、'.join(sorted(wrong))}")
    return problems


def check_ng_words(text: str) -> list[str]:
    found = [w for w in NG_WORDS if w in text]
    for sentence in re.split(r"(?<=[。！？\n])", text):
        if "必ず" in sentence and not re.search(r"(ではありません|とは限りません|わけではありません)", sentence):
            found.append("必ず")
            break
    return [f"使わない言葉が含まれています：{'、'.join(dict.fromkeys(found))}"] if found else []


def check_commas(text: str) -> list[str]:
    long = [s for s in re.split(r"(?<=[。！？])|\n", text) if s and s.count("、") > 2]
    return [f"読点が3つ以上の文があります：{'、'.join('「' + s.strip()[:20] + '…」' for s in long)}"] if long else []


RUN_MIN, PROMPT_PIECE, LEFTOVER_MIN = 20, 8, 15


def find_example_copies(text: str, example: str, prompt: str) -> list[str]:
    """お手本と20字以上同じ文が続く所（指示文にもある決まり文句は除く）。"""
    t, ex, pr = _norm(text), _norm(example), _norm(prompt)
    copies, i = [], 0
    while i < len(t):
        length = 0
        while i + length < len(t) and t[i:i + length + 1] in ex:
            length += 1
        if length >= RUN_MIN:
            run = t[i:i + length]
            covered = [False] * len(run)
            for a in range(len(run) - PROMPT_PIECE + 1):
                if run[a:a + PROMPT_PIECE] in pr:
                    for b in range(a, a + PROMPT_PIECE):
                        covered[b] = True
            streak = longest = 0
            for c in covered:
                streak = 0 if c else streak + 1
                longest = max(longest, streak)
            if longest >= LEFTOVER_MIN:
                copies.append(run)
            i += length
        else:
            i += 1
    return copies


LEFTOVER = re.compile(r"【(?!本鑑定希望】)[^】]*】|\{\{[^}]*\}\}")


def run_checks(result: dict, name: str, partner: str, example: str, prompt: str,
               short_consult: bool = False) -> tuple[int, list[str], list[str]]:
    problems: list[str] = []
    text = ai_text(result, AI_FIELDS + CTA_FIELDS)
    n = count_chars(ai_text(result))
    low, high = (SHORT_MIN, LENGTH_RANGE[1]) if short_consult else LENGTH_RANGE
    if not (low <= n <= high):
        problems.append(f"AIが書いた部分が{n}字です（{low}〜{high}字にしてください）。")
    problems += check_name(text, name, partner)
    problems += check_ng_words(text)
    warnings = check_commas(text)
    left = LEFTOVER.findall(text)
    if left:
        problems.append(f"書き残しがあります：{'、'.join(dict.fromkeys(left))}")
    lines = [s for s in (result.get("kokoroatari") or []) if s and s.strip()]
    if not 2 <= len(lines) <= 3:
        problems.append(f"kokoroatari が{len(lines)}つです（2〜3つにしてください）。")
    empty = [k for k in AI_FIELDS + CTA_FIELDS if not ai_text(result, [k]).strip()]
    if empty:
        problems.append(f"空の項目があります：{'、'.join(empty)}")
    copies = find_example_copies(text, example, prompt)
    if copies:
        problems.append("お手本と同じ文が続いている所があります：" + "、".join(f"「{c[:30]}…」" for c in copies))
    return n, problems, warnings


def check_silence(document: str, partner: str, silence: dict | None) -> list[str]:
    if not silence:
        return ["沈黙タイプがないのに、沈黙タイプの段落が入っています。"] if "の沈黙は「" in document else []
    return [] if silence_paragraph(partner, silence) in document else ["沈黙タイプの段落が、決まった文のまま入っていません。"]


STAR_INPUTS = ["client_materials", "partner_materials", "pair_material"]


def check_star_names(text: str) -> list[str]:
    """太陽と月の星座は添削で確かめる（計算どおりの名前は残せる）。ここではほかの星の名前を見る。"""
    named = [w for w in ("水星", "金星", "火星") if w in text]
    return [f"星の名前は書かないでください：{'、'.join(named)}"] if named else []


# ---- テンプレートへの差し込み ----
def fill_vars(text: str, values: dict) -> str:
    return re.sub(r"\{\{\s*(\w+)\s*\}\}", lambda m: str(values[m.group(1)]) if m.group(1) in values else m.group(0), text)


def fill_ai(text: str, result: dict) -> str:
    def kokoro(m):
        items = result.get("kokoroatari") or []
        n = int(m.group(1)) - 1
        return items[n].strip() if n < len(items) else ""

    text = re.sub(r"【kokoroatari\s*(\d)行目】", kokoro, text)
    return re.sub(r"【(\w+)】", lambda m: str(result[m.group(1)]).strip() if m.group(1) in result else m.group(0), text)


def build_document(template: str, cta: str, result: dict, values: dict) -> str:
    cta_text = fill_vars(fill_ai(cta, result), values).strip()
    doc = fill_vars(fill_ai(template, result), {**values, "CTA": cta_text})
    doc = "\n".join(line.rstrip() for line in doc.splitlines())
    return re.sub(r"\n{3,}", "\n\n", doc).strip() + "\n"


# ---- レシピ（Notionの非公開ページ） ----
def parse_recipe(blocks: list[dict], names: list[str] | None = None) -> dict[str, str]:
    names = names or RECIPE_FILES
    files: dict[str, list[str]] = {}
    current = None
    for b in blocks:
        kind = b.get("type")
        if kind in ("heading_1", "heading_2", "heading_3"):
            title = "".join(r.get("plain_text", "") for r in b[kind].get("rich_text", [])).strip()
            current = title if title in names else None
        elif kind == "code" and current:
            files.setdefault(current, []).append(
                "".join(r.get("plain_text", "") for r in b["code"].get("rich_text", [])))
    return {k: "\n".join(v).lstrip("﻿") for k, v in files.items()}


class NotionRecipe:
    def __init__(self, notion):
        self.notion = notion
        self._cache: tuple[float, dict] | None = None
        self.page_id: str | None = None
        self._children: dict[str, tuple[float, dict]] = {}

    def _find_page(self) -> str | None:
        r = self.notion.http.post(f"{API}/search", headers=self.notion._headers(), timeout=20, json={
            "query": RECIPE_TITLE, "filter": {"property": "object", "value": "page"}})
        r.raise_for_status()
        for page in r.json().get("results", []):
            title = "".join(t.get("plain_text", "") for p in page.get("properties", {}).values()
                            if p.get("type") == "title" for t in p.get("title", []))
            if title.strip() == RECIPE_TITLE:
                return page["id"]
        return None

    def _blocks(self, block_id: str) -> list[dict]:
        blocks, cursor = [], None
        for _ in range(50):
            params = {"page_size": 100, **({"start_cursor": cursor} if cursor else {})}
            r = self.notion.http.get(f"{API}/blocks/{block_id}/children", headers=self.notion._headers(),
                                     params=params, timeout=20)
            r.raise_for_status()
            data = r.json()
            blocks += data.get("results", [])
            if not data.get("has_more"):
                break
            cursor = data.get("next_cursor")
        return blocks

    def get(self, max_age: float = RECIPE_CACHE_SECONDS) -> dict[str, str]:
        if self._cache and time.time() - self._cache[0] < max_age:
            return self._cache[1]
        page_id = self.page_id or self._find_page()
        if not page_id:
            raise RuntimeError(f"Notionにページ「{RECIPE_TITLE}」が見つかりません（Botに接続されていない可能性）")
        self.page_id = page_id
        files = parse_recipe(self._blocks(page_id))
        missing = [f for f in RECIPE_FILES if not files.get(f, "").strip()]
        if missing:
            raise RuntimeError(f"レシピに見出しが足りません：{'、'.join(missing)}")
        self._cache = (time.time(), files)
        return files

    def get_itoyomi(self, max_age: float = RECIPE_CACHE_SECONDS) -> dict[str, str]:
        """糸よみ版のレシピ（今までのレシピのページの中にある子ページ）。今までのレシピと合わせて返す。"""
        from . import itoyomi_kantei as ito

        return {**self.get(max_age), **self._child(ito.MATERIALS_TITLE, ito.MATERIALS_FILES, max_age),
                **self._child(ito.RECIPE_TITLE, ito.RECIPE_FILES, max_age)}

    def get_tensaku(self, max_age: float = RECIPE_CACHE_SECONDS) -> dict[str, str]:
        """添削のルール（今までのレシピのページの中にある子ページ）。"""
        from . import tensaku

        self.get(max_age)
        return self._child(tensaku.RECIPE_TITLE, tensaku.RECIPE_FILES, max_age)

    def _child(self, title: str, names: list[str], max_age: float) -> dict[str, str]:
        cached = self._children.get(title)
        if cached and time.time() - cached[0] < max_age:
            return cached[1]
        child = next((b["id"] for b in self._blocks(self.page_id) if b.get("type") == "child_page"
                      and b["child_page"].get("title", "").strip() == title), None)
        if not child:
            raise RuntimeError(f"レシピのページの中に「{title}」が見つかりません")
        files = parse_recipe(self._blocks(child), names)
        missing = [f for f in names if not files.get(f, "").strip()]
        if missing:
            raise RuntimeError(f"「{title}」に見出しが足りません：{'、'.join(missing)}")
        self._children[title] = (time.time(), files)
        return files


# ---- Claude ----
def make_claude_asker(client=None, model: str = MODEL):
    import anthropic

    client = client or anthropic.Anthropic()

    def ask(system: str, problems: list[str], schema: dict = OUTPUT_SCHEMA,
            message: str = "上の情報をもとに、無料鑑定書の各項目をJSONで書いてください。") -> dict:
        if problems:
            message += "\n\n# 前回の文章の問題点（直してください）\n" + "\n".join(f"- {p}" for p in problems)
        with client.beta.messages.stream(
            model=model,
            max_tokens=32000,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",  # 万一断られたときは、別のモデルで自動でやり直す
            system=system,
            output_config={"effort": "medium", "format": {"type": "json_schema", "schema": schema}},
            messages=[{"role": "user", "content": message}],
        ) as stream:
            response = stream.get_final_message()
        if response.stop_reason == "refusal":
            raise RuntimeError("AIが今回の相談内容への回答を控えました。内容を確認してください。")
        if response.stop_reason == "max_tokens":
            raise RuntimeError("AIの文章が長すぎて途中で切れました。")
        text = "".join(b.text for b in response.content if b.type == "text")
        return json.loads(text)

    return ask


# ---- 本体 ----
def create_kanteisho(inp: dict, recipe: dict[str, str], ask, card: dict | None = None) -> dict:
    ongoing = inp["relation"] == "続いている関係"
    template = recipe["template_ongoing.txt" if ongoing else "template.txt"]
    cta = recipe["cta_ongoing.txt" if ongoing else "cta.txt"]
    example = recipe["example.txt"]
    card = card or draw_card()
    silence = silence_type_of(inp.get("partner_month"), inp.get("partner_day")) if inp.get("silent") else None
    values = {
        "name": inp["name"], "partner": inp["partner"], "consult": inp["consult"], "pain": inp["pain"],
        "wish": inp["wish"], "card": card["name"], "position": card["position"],
        "silence": silence_paragraph(inp["partner"], silence),
        "silence_type": f"{silence['name']}({silence['description']})" if silence else "なし",
        "relation_type": inp["relation"],
        # 星の材料（指示文に {{client_materials}} などがあるときだけ使われる）
        **{k: inp.get(k) or "なし" for k in STAR_INPUTS},
    }
    filled_prompt = fill_vars(recipe["prompt.txt"], values)
    short = count_chars(inp["consult"] + inp["pain"] + inp["wish"]) < SHORT_CONSULT_CHARS
    system = (f"{filled_prompt}\n\n# お手本（型の見本。言い回しはそのまま使わない）\n{example}"
              f"\n\n# 無料鑑定の書き方ルール（上の決まりと食い違うときは上の決まりを優先する）\n"
              f"{recipe['free_reading_writing_rules.md']}"
              f"\n\n# フィードバックの蓄積（鑑定文に関わるものは反映する。上の決まりと食い違うときは上の決まりを優先する）\n"
              f"{recipe['fb_rules.md']}"
              f"\n\n# お客様の声（何が心に届いたかの参考。言葉をそのまま写さない）\n{recipe['client_voices.md']}")

    def assemble(result: dict) -> dict:
        """項目をテンプレートに差し込んでチェックする（添削のあとにも同じものを使う）。"""
        n, problems, warnings = run_checks(result, inp["name"], inp["partner"], example, filled_prompt, short)
        document = build_document(template, cta, result, values)
        if inp["partner"] == "彼":  # 名前を聞いていないときの「彼さん」は不自然なので「彼」にする
            document = document.replace("彼さん", "彼")
        if any(inp.get(k) not in (None, "", "なし") for k in STAR_INPUTS):
            problems += check_star_names(ai_text(result, AI_FIELDS + CTA_FIELDS))
        left = [s for s in LEFTOVER.findall(document) if s not in json.dumps(result, ensure_ascii=False)]
        if left:
            problems.append(f"雛形に書き残しがあります：{'、'.join(dict.fromkeys(left))}")
        problems += check_silence(document, inp["partner"], silence)
        return {"document": document, "chars": n, "problems": problems, "warnings": warnings, "result": result}

    best = None
    problems: list[str] = []
    for _attempt in range(MAX_RETRIES + 1):
        result = ask(system, problems)
        if (result.get("safety") or "").strip():
            return {"status": "要確認", "safety": result["safety"].strip(), "card": card,
                    "relation": inp["relation"], "silence": silence}
        made = assemble(result)
        problems = made["problems"]
        if best is None or len(problems) < len(best["problems"]):
            best = {**made, "assemble": assemble}
        if not problems:
            break
    return {"status": "合格" if not best["problems"] else "未合格", "card": card, "relation": inp["relation"],
            "silence": silence, **best}


def document_blocks(document: str) -> list[dict]:
    """1段落＝1ブロック。段落の中の行は、ブロックの中の改行にする（Notionで見たままLINEに届く）。"""
    blocks = []
    for para in re.split(r"\n\s*\n", document.strip("\n")):
        para = para.strip("\n")
        if not para:
            continue
        chunks = [para[i:i + TEXT_LIMIT] for i in range(0, len(para), TEXT_LIMIT)]
        rich = [{"type": "text", "text": {"content": c}} for c in chunks]
        blocks.append({"object": "block", "type": "paragraph", "paragraph": {"rich_text": rich}})
    return blocks


def summary_memo(out: dict) -> str:
    card = out["card"]
    silence = out.get("silence")
    style = f"（{out['style']}）" if out.get("style") else ""
    drawn = f"{card['name']}の{card['position']}" if card else "なし（星から作成）"
    lines = [f"【自動作成{style}】カード：{drawn}／関係：{out['relation']}"
             + (f"／沈黙タイプ：{silence['name']}" if silence else "")]
    if out.get("review"):
        lines.insert(0, f"【要確認】{'／'.join(out['review'])}。送る前に、必ず全文を読んでください。")
    if out.get("tensaku"):
        from .tensaku import memo_lines

        lines += memo_lines(out["tensaku"])
    if out.get("note"):
        lines.append(out["note"])
    if out["status"] == "要確認":
        lines.append("命や安全に関わる内容の可能性があるため、鑑定書は作っていません。下は返信の案です。")
        lines.append(out["safety"])
    else:
        lines.append(f"チェック：{out['status']}（{out['chars']}字）")
        lines += [f"・{p}" for p in out["problems"]]
        lines += [f"・注意：{w}" for w in out["warnings"]]
    return "\n".join(lines)


class KanteiWriter:
    """受付ページに、鑑定書を自動で書き込む。"""

    def __init__(self, notion, recipe=None, ask=None, new_style=None, use_tensaku=None):
        """new_style(user_id) が True の方には糸よみ版の型で書き、use_tensaku(user_id) が True の方の分は添削する。"""
        self.notion = notion
        self.use_tensaku = use_tensaku
        self.new_style = new_style
        self.recipe = recipe or NotionRecipe(notion)
        self._ask = ask
        self.on_done = None  # 書き終わったら呼ぶ（せのりんかさんのLINEへのお知らせ）

    @property
    def ask(self):
        if self._ask is None:
            self._ask = make_claude_asker()
        return self._ask

    def _patch_page(self, page_id: str, status: str | None, memo: str) -> None:
        props: dict = {"メモ": {"rich_text": [{"type": "text", "text": {"content": memo[:2000]}}]}}
        if status:
            props["対応状況"] = {"status": {"name": status}}
        r = self.notion.http.patch(f"{API}/pages/{page_id}", headers=self.notion._headers(),
                                   json={"properties": props}, timeout=20)
        r.raise_for_status()

    def _append(self, page_id: str, blocks: list[dict]) -> None:
        for i in range(0, len(blocks), 100):
            r = self.notion.http.patch(f"{API}/blocks/{page_id}/children", headers=self.notion._headers(),
                                       json={"children": blocks[i:i + 100]}, timeout=30)
            r.raise_for_status()

    def _create(self, values: dict[str, str], user_id: str) -> dict:
        out = self._create_reading(values, user_id)
        if has_several_names(values):  # 表示名の最初だけを呼び名にしてよいか、人が確かめる
            out = {**out, "review": list(dict.fromkeys([*(out.get("review") or []),
                                                       "呼び名の確認（名前の欄に複数の名前があるかもしれません）"]))}
        return out

    def _create_reading(self, values: dict[str, str], user_id: str) -> dict:
        if not (self.new_style and self.new_style(user_id)):
            inp = self._with_stars(build_input(values), values)
            return self._edit(create_kanteisho(inp, self.recipe.get(), self.ask), inp, values, user_id)
        from . import itoyomi_kantei as ito

        inp = ito.build_input(values)
        if inp["relation"] == "続いている関係":  # 今までの文章のまま、見出しと記号だけ外す
            inp = self._with_stars(inp, values)
            out = create_kanteisho(inp, self.recipe.get(), self.ask)
            if out.get("document"):
                out["review"] = ito.review_reasons(inp)
                out = self._edit(out, inp, values, user_id)
                out["document"] = ito.strip_headings(out["document"])
            return out
        try:
            recipe = self.recipe.get_itoyomi()
        except Exception:  # noqa: BLE001 - 新しい型が読めなくても、鑑定書は作る
            log.exception("糸よみ版のレシピを読めませんでした")
            inp = build_input(values)
            out = self._edit(create_kanteisho(inp, self.recipe.get(), self.ask), inp, values, user_id)
            return {**out, "note": "\n".join(filter(None, [
                "※糸よみ版のレシピが読めなかったため、今までの型で作りました。", out.get("note")]))}
        return self._edit(ito.create(inp, recipe, self.ask), inp, values, user_id)

    def _with_stars(self, inp: dict, values: dict[str, str]) -> dict:
        """今までの型にも、お二人の星の材料を渡す。読めないときは、星なしで作る。"""
        try:
            from . import aisho
            from . import itoyomi_kantei as ito

            full = ito.build_input(values)
            materials = ito.parse_materials(self.recipe.get_itoyomi()["star_materials.txt"])
            return {**inp,
                    "client_materials": ito.material_lines(full["client_stars"], materials) or "なし",
                    "partner_materials": ito.material_lines(full["partner_stars"], materials) or "なし",
                    "pair_material": aisho.pair_material(full["pair_keys"], materials)}
        except Exception:  # noqa: BLE001 - 星の材料がなくても、鑑定書は作る
            log.exception("星の材料を読めませんでした")
            return inp

    def _edit(self, out: dict, inp: dict, values: dict[str, str], user_id: str) -> dict:
        """できた鑑定書を添削する。何があっても、下書きは必ず残す。"""
        try:
            if not out.get("document") or not (self.use_tensaku and self.use_tensaku(user_id)):
                return out
            from . import itoyomi_kantei as ito
            from . import tensaku

            full = ito.build_input(values)
            stars = {"client": full["client_stars"], "partner": full["partner_stars"], "client_age": full["client_age"],
                     "pair_keys": full["pair_keys"]}
            try:
                recipe = self.recipe.get_itoyomi()
            except Exception:  # noqa: BLE001 - 星の材料が読めないときは、星なしで添削する
                recipe = self.recipe.get()
            route = "糸よみアプリの申し込み文" if "糸よみの結果" in values else "公式LINEの質問への回答"
            return tensaku.edit(out, inp, stars, recipe, self.recipe.get_tensaku(), self.ask, route)
        except Exception as exc:  # noqa: BLE001
            log.exception("鑑定書の添削に失敗しました")
            return {**out, "note": f"※添削ができなかったので、下書きのままです（{type(exc).__name__}：{str(exc)[:80]}）。"}

    def _keep_draft(self, page_id: str, draft: str) -> None:
        """添削前の下書きを、送られる見出しより上に、閉じた状態で残す（ここはLINEに送られない）。"""
        blocks = self.recipe._blocks(page_id)
        at = next(i for i, b in enumerate(blocks) if b.get("type", "").startswith("heading")
                  and "鑑定書" in "".join(r.get("plain_text", "") for r in b[b["type"]].get("rich_text", [])))
        if at == 0:
            return
        toggle = {"object": "block", "type": "toggle", "toggle": {
            "rich_text": [{"type": "text", "text": {"content": "添削前の下書き（見比べる用。LINEには送られません）"}}],
            "children": document_blocks(draft)[:100]}}
        r = self.notion.http.patch(f"{API}/blocks/{page_id}/children", headers=self.notion._headers(),
                                   json={"children": [toggle], "after": blocks[at - 1]["id"]}, timeout=30)
        r.raise_for_status()

    def write(self, page_id: str, values: dict[str, str], user_id: str = "") -> dict:
        try:
            out = self._create(values, user_id)
        except Exception as exc:  # noqa: BLE001
            log.exception("鑑定書の自動作成に失敗しました（%s）", page_id)
            self._patch_page(page_id, None, f"【自動作成できませんでした】{exc}"[:2000])
            self._done(page_id)
            return {"status": "失敗"}
        if out["status"] == "要確認":
            self._patch_page(page_id, None, summary_memo(out))
            self._done(page_id)
            return out
        if self.use_tensaku and self.use_tensaku(user_id):  # 添削を通す方の分は、スマホ用の改行にする
            from .layout import phone_layout

            out["document"] = phone_layout(out["document"])
        self._append(page_id, document_blocks(out["document"]))
        self._patch_page(page_id, "鑑定文作成中", summary_memo(out))
        if (out.get("tensaku") or {}).get("used"):
            try:
                self._keep_draft(page_id, out["tensaku"]["before"])
            except Exception:  # noqa: BLE001 - 下書きを残せなくても、鑑定書はできている
                log.exception("添削前の下書きを残せませんでした（%s）", page_id)
        log.info("鑑定書を自動作成しました（%s, %s）", page_id, out["status"])
        self._done(page_id)
        return out

    def _done(self, page_id: str) -> None:
        """書き終わりのお知らせ。失敗しても、鑑定書づくりには影響させない。"""
        if self.on_done:
            try:
                self.on_done(page_id)
            except Exception:  # noqa: BLE001
                log.exception("鑑定書のお知らせを送れませんでした（%s）", page_id)

    def write_in_background(self, page_id: str, values: dict[str, str], user_id: str = "") -> None:
        threading.Thread(target=self.write, args=(page_id, values, user_id), daemon=True).start()
