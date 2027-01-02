"""無料鑑定書の「糸よみ版」の型（2027年1月〜）。

相談者の質問に必ず答え、時期と具体策は本鑑定に残す。見出しなし・全体2,500字以内。
・星座と沈黙タイプは、糸よみの結果かプログラムで決める（AIに計算させない。文に出すのもプログラム）
・指示文・テンプレート・見本・星の材料は、Notionの非公開ページ「…糸よみ版2」（星の材料は「…糸よみ版」）から読む
・「続いている関係」の方は今までの型を使い、見出しと記号だけ外す（strip_headings）
"""

from __future__ import annotations

import re
from datetime import date

from . import aisho
from . import kantei as base
from .records import now_jst
from .stars import SIGNS, STARS, planet_signs

RECIPE_TITLE = "せのりんかBot 鑑定書レシピ 糸よみ版2"
RECIPE_FILES = ["itoyomi_prompt.txt", "itoyomi_template.txt", "itoyomi_example.txt"]
MATERIALS_TITLE = "せのりんかBot 鑑定書レシピ 糸よみ版"
MATERIALS_FILES = ["star_materials.txt"]
TOTAL_RANGE = (2000, 2500)  # 鑑定書全体の字数（改行と固定文を含む）
MOON_SHARE_MIN = 0.6  # 月の星座が一日の中で変わる日は、これより長くいる星座だけ「〜あたり」と書く
ADULT_AGE = 18

TEXT_FIELDS = ["situation", "questions", "empathy", "kantei_feeling", "not_your_fault", "client_character",
               "client_inner", "partner_character", "answer", "honne", "silence_reason", "honest", "future", "other_answers",
               "not_yet", "closing"]
LIST_FIELDS = {"kokoroatari": 3, "paid_items": 3}  # paid_items は「本鑑定では」の3行
SCHEMA = {
    "type": "object",
    "properties": {
        **{k: {"type": "string"} for k in TEXT_FIELDS},
        **{k: {"type": "array", "items": {"type": "string"}} for k in LIST_FIELDS},
        "contact_stopped": {"type": "boolean"},
        "review_reasons": {"type": "array", "items": {"type": "string"}},
        "safety": {"type": "string"},
    },
    "required": TEXT_FIELDS + list(LIST_FIELDS) + ["contact_stopped", "review_reasons", "safety"],
    "additionalProperties": False,
}

# 送る前に、せのりんかさんに必ず読んでほしい相談（メモに出すだけで、鑑定書は作る）
REVIEW_WORDS = {
    "複雑恋愛・既婚・不倫": ["複雑恋愛", "既婚", "不倫", "妻子", "奥さん", "奥様", "彼の妻", "彼の家庭", "離婚"],
    "お金・詐欺": ["詐欺", "借金", "お金を貸", "お金を渡", "送金", "投資"],
    "強い不安・自分を責める言葉": ["私が悪い", "私のせい", "価値がない", "生きて", "眠れない", "食べられない"],
}
SERIOUS_WORDS = ["既婚", "不倫", "複雑", "家庭が", "離婚", "詐欺", "借金", "お金", "強い不安", "責め", "18歳", "未成年", "暴力",
                 "命", "自傷", "死", "つきまと", "ストーカー", "妊娠", "病気"]


# ---- 申し込みの読み取り ----
def parse_birth(answer: str) -> dict:
    """「Ai　1990年1月1日　9時05分生まれ」→ {"date": date, "hour": 9, "minute": 5}。年が無ければ date は None。"""
    s = base._nfkc(answer)
    month, day = base.parse_month_day(answer)
    out = {"date": None, "month": month, "day": day, "hour": None, "minute": 0}
    m = (re.search(r"((?:19|20)\d{2})[^\d]{0,3}\d{1,2}[^\d]{1,3}\d{1,2}", s)
         or re.search(r"((?:19|20)\d{2})\d{4}", s))
    if m and month and day:
        try:
            out["date"] = date(int(m.group(1)), month, day)
        except ValueError:
            return {**out, "month": None, "day": None}
    t = re.search(r"(\d{1,2})時(?:(\d{1,2})分)?", s)
    if t and int(t.group(1)) < 24 and int(t.group(2) or 0) < 60:
        out["hour"], out["minute"] = int(t.group(1)), int(t.group(2) or 0)
    return out


def age_of(born: date | None, today: date) -> int | None:
    if born is None:
        return None
    return today.year - born.year - ((today.month, today.day) < (born.month, born.day))


def stars_of(birth: dict, told_sun: str = "") -> dict[str, str]:
    """{"太陽": "みずがめ座", "月": "うお座あたり", ...}。分からない星は入れない。"""
    stars: dict[str, str] = {}
    if birth["date"]:
        for star, r in planet_signs(birth["date"], birth["hour"], birth["minute"]).items():
            if star == "月" and not r["certain"]:
                if r["share"] >= MOON_SHARE_MIN:
                    stars[star] = r["sign"] + "あたり"
                continue
            stars[star] = r["sign"]
    elif birth["month"] and base.silence_type_of(birth["month"], birth["day"]):
        stars["太陽"] = base.zodiac_of(birth["month"], birth["day"])
    if told_sun in SIGNS:  # 糸よみの画面でお客様が見た星座に合わせる
        stars["太陽"] = told_sun
    return stars


def build_input(values: dict[str, str]) -> dict:
    def pick(prefix: str) -> str:
        return next((v for k, v in values.items() if k.startswith(prefix)), "") or ""

    inp = base.build_input(values)
    told = base._nfkc(pick("糸よみの結果"))

    def told_sign(who: str) -> str:
        m = re.search(rf"(?:^|/)\s*{who}:([^(/\s]+座)", told)
        return m.group(1) if m else ""

    me, his = parse_birth(pick("ご本人")), parse_birth(pick("お相手"))
    client, partner = stars_of(me, told_sign("私")), stars_of(his, told_sign("彼"))
    m = re.search(r"彼の沈黙:([^/\s]+)", told)
    name = m.group(1) if m else base.SIGN_TO_SILENCE.get(partner.get("太陽", ""), "")
    silence = next((t for t in base.SILENCE_TYPES if t["name"] == name), None)
    now = inp["consult"].strip()
    # なりたい未来の「結婚したい」で「続いている関係」と間違えないよう、今の状況だけで決める
    relation = "続いている関係" if now == "夫婦" else base.guess_relation(f"{now}\n{inp['pain']}")
    today = now_jst().date()
    ages = [age_of(me["date"], today), age_of(his["date"], today)]
    minor = any(a is not None and a < ADULT_AGE for a in ages)  # 18歳未満の方がいるときは、相性は出さない
    return {**inp, "pair_keys": [] if minor else aisho.pair_keys(me, his), "relation": relation, "client_stars": client, "partner_stars": partner, "silence_type": silence,
            "client_age": age_of(me["date"], today), "partner_age": age_of(his["date"], today)}


# ---- プログラムが書く文 ----
def stars_line(who: str, stars: dict[str, str]) -> str:
    if "太陽" not in stars:
        return ""
    moon = stars.get("月", "")
    if not moon:
        return f"{who}は太陽が{stars['太陽']}にある方です。"
    return f"{who}は太陽が{stars['太陽']}、月{'は' if moon.endswith('あたり') else 'が'}{moon}にある方です。"


def star_line(head: str, sign: str | None, tail: str) -> str:
    return f"{head}{sign}{tail}" if sign else ""


def parse_materials(text: str) -> dict[tuple[str, str], str]:
    """「月｜かに座｜身内の安心が…」の行を読む。"""
    out = {}
    for line in text.splitlines():
        parts = [p.strip() for p in re.split(r"[｜|]", line, maxsplit=2)]
        if len(parts) == 3 and all(parts):
            out[(parts[0], parts[1])] = parts[2]
    return out


def material_lines(stars: dict[str, str], materials: dict) -> str:
    lines = [f"- {star}：{materials[(star, stars[star].replace('あたり', ''))]}" for star in STARS
             if star in stars and (star, stars[star].replace("あたり", "")) in materials]
    return "\n".join(lines) or "なし（相談文から読めることだけで書く）"


def one_sentence_per_line(text: str) -> str:
    """1行を1文までにする（「」の中では折らない）。"""
    out, depth = "", 0
    text = text.strip()
    for i, ch in enumerate(text):
        out += ch
        depth += (ch in "「『（") - (ch in "」』）")
        nxt = text[i + 1:i + 2]
        if ch in "。？！" and depth <= 0 and nxt and nxt not in "\n。？！」』）":
            out += "\n"
    return "\n".join(line.strip() for line in out.splitlines())


def tidy(result: dict) -> dict:
    out = dict(result)
    for k in TEXT_FIELDS:
        out[k] = one_sentence_per_line(str(result.get(k) or ""))
    out["kokoroatari"] = [s if s.startswith("「") else f"「{s}」"
                          for s in (x.strip() for x in result.get("kokoroatari") or []) if s]
    out["paid_items"] = ["・" + s.strip().lstrip("・- ").rstrip("。")
                         for s in result.get("paid_items") or [] if s.strip()]
    return out


def build_document(template: str, inp: dict, result: dict, card: dict | None) -> str:
    partner, silence = inp["partner"], inp["silence_type"]
    stopped = bool(result.get("contact_stopped"))
    minor = inp["client_age"] is not None and inp["client_age"] < ADULT_AGE
    values = {
        "name": inp["name"], "partner": partner,
        "client_stars": stars_line(f"{inp['name']}様", inp["client_stars"]),
        "client_sun": star_line(f"{inp['name']}様の太陽は", inp["client_stars"].get("太陽"), "です。"),
        "client_moon": star_line("けれど月は", inp["client_stars"].get("月"), "にあります。"),
        "partner_sun": star_line(f"{partner}の太陽は", inp["partner_stars"].get("太陽"), "です。"),
        "partner_intro": (f"続いて、{partner}を星から視ていきます。" if inp["partner_stars"]
                          else f"{partner}のことは、カードから視ていきます。"),
        "card_block": (f"{partner}の本音をカードで視ると「{card['name']}」の{card['position']}が出てきました。\n"
                       if card else ""),
        "partner_stars": stars_line(partner, inp["partner_stars"]),
        "question_line": ("では、なぜお返事は届かないのか。" if stopped
                          else "では、なぜ言葉にしてくれないのか。"),
        "silence_block": (f"{partner}の沈黙は「{silence['name']}」です。"
                          if stopped and silence else ""),
        "told": f"{partner}のお気持ちと" + ("沈黙の理由" if stopped else "言葉にできない理由") + "、本音の入り口",
    }
    # 18歳未満の方には、本鑑定の案内を入れない
    doc = re.sub(r"\{\{#CTA\}\}(.*?)\{\{/CTA\}\}", "" if minor else r"\1", template, flags=re.S)
    joined = {**result, **{k: "\n".join(result[k]) for k in LIST_FIELDS}}
    doc = re.sub(r"【(\w+)】", lambda m: joined[m.group(1)] if m.group(1) in joined else m.group(0), doc)
    doc = base.fill_vars(doc, values)
    if partner == "彼":  # 名前を聞いていないときの「彼さん」は不自然なので「彼」にする
        doc = doc.replace("彼さん", "彼")
    doc = "\n".join(line.rstrip() for line in doc.splitlines())
    return re.sub(r"\n{3,}", "\n\n", doc).strip() + "\n"


# ---- チェック ----
def run_checks(result: dict, document: str, inp: dict, example: str, prompt: str) -> tuple[int, list[str], list[str]]:
    problems: list[str] = []
    ai = "\n".join([result[k] for k in TEXT_FIELDS] + [s for k in LIST_FIELDS for s in result[k]])
    n, (low, high) = len(document.strip()), TOTAL_RANGE
    if inp["client_age"] is not None and inp["client_age"] < ADULT_AGE:
        low = 1500  # 本鑑定の案内が入らないぶん短い
    if not low <= n <= high:
        problems.append(f"鑑定書全体が{n}字です（{low}〜{high}字。今より{'短く' if n > high else '長く'}してください）。")
    problems += base.check_name(document, inp["name"], inp["partner"])
    problems += base.check_ng_words(document)
    hits = [w for w in ("十分に可能性がある", "すれば叶う") if w in ai]
    if hits:
        problems.append(f"使わない言い方があります：{'、'.join(hits)}")
    for k, count in LIST_FIELDS.items():
        if len(result[k]) != count:
            problems.append(f"{k} が{len(result[k])}つです（{count}つにしてください）。")
    empty = [k for k in TEXT_FIELDS if not result[k].strip()]
    if empty:
        problems.append(f"空の項目があります：{'、'.join(empty)}")
    if not result["answer"].startswith("結論からお伝えすると"):
        problems.append("answer は「結論からお伝えすると、」で始めてください。")
    named = [w for w in ["水星", "金星", "火星", *SIGNS] if w in ai]
    if named:
        problems.append(f"星や星座の名前は、プログラムが書くので書かないでください：{'、'.join(named)}")
    left = [s for s in base.LEFTOVER.findall(document)]
    if left:
        problems.append(f"書き残しがあります：{'、'.join(dict.fromkeys(left))}")
    copies = base.find_example_copies(ai, example, prompt)
    if copies:
        problems.append("お手本と同じ文が続いている所があります：" + "、".join(f"「{c[:30]}…」" for c in copies))
    return n, problems, base.check_commas(ai)


def review_reasons(inp: dict, result: dict | None = None) -> list[str]:
    text = base._nfkc("\n".join([inp["consult"], inp["pain"], inp["wish"]]))
    reasons = [label for label, words in REVIEW_WORDS.items() if any(w in text for w in words)]
    if inp["client_age"] is not None and inp["client_age"] < ADULT_AGE:
        reasons.append("18歳未満（本鑑定の案内は入れていません）")
    # AIの理由は、本当に人の目が要るものだけ残す（字数や言い回しの確認は、プログラムと添削で見ている）
    reasons += [str(r).strip()[:60] for r in (result or {}).get("review_reasons") or []
                if any(w in str(r) for w in SERIOUS_WORDS)]
    return list(dict.fromkeys(reasons))


# ---- 本体 ----
def create(inp: dict, recipe: dict[str, str], ask, card: dict | None = None) -> dict:
    """recipe は今までのレシピと、糸よみ版のレシピを合わせたもの。"""
    common = {"relation": inp["relation"], "silence": inp["silence_type"], "style": "糸よみ版"}
    age, his_age = inp["client_age"], inp["partner_age"]
    if age is not None and age < ADULT_AGE and his_age is not None and his_age >= ADULT_AGE:
        return {**common, "status": "要確認", "card": None,
                "safety": "ご本人が18歳未満で、お相手が成人の可能性があります。鑑定書は作っていません。"
                          "直接お返事して、必要なら相談窓口をご案内してください。"}
    # カードは、お相手の生年月日がなく星で視られないときだけ引く
    card = None if inp["partner_stars"] else (card or base.draw_card())
    materials = parse_materials(recipe["star_materials.txt"])
    silence = inp["silence_type"]
    values = {
        "name": inp["name"], "partner": inp["partner"], "consult": inp["consult"], "pain": inp["pain"],
        "wish": inp["wish"],
        "client_materials": material_lines(inp["client_stars"], materials),
        "partner_materials": material_lines(inp["partner_stars"], materials),
        "pair_material": aisho.pair_material(inp.get("pair_keys") or [], materials),
        "card": f"「{card['name']}」の{card['position']}" if card else "なし（引いていない）",
        "silence_name": silence["name"] if silence else "なし",
        "silence_flow": materials.get(("沈黙", silence["name"]), "なし") if silence else "なし",
        "under_18": "はい" if age is not None and age < ADULT_AGE else "いいえ",
    }
    prompt = base.fill_vars(recipe["itoyomi_prompt.txt"], values)
    example = recipe["itoyomi_example.txt"]
    system = (f"{prompt}\n\n# お手本（型の見本。言い回しも出来事も写さない）\n{example}"
              f"\n\n# 無料鑑定の書き方ルール（上の決まりと食い違うときは上の決まりを優先する）\n"
              f"{recipe['free_reading_writing_rules.md']}"
              f"\n\n# お客様の声（何が心に届いたかの参考。言葉をそのまま写さない）\n{recipe['client_voices.md']}")

    def assemble(result: dict) -> dict:
        """項目をテンプレートに差し込んでチェックする（添削のあとにも同じものを使う）。"""
        result = tidy(result)
        document = build_document(recipe["itoyomi_template.txt"], inp, result, card)
        n, problems, warnings = run_checks(result, document, inp, example, prompt)
        return {"document": document, "chars": n, "problems": problems, "warnings": warnings, "result": result}

    best, problems = None, []
    for _attempt in range(base.MAX_RETRIES + 1):
        raw = ask(system, problems, SCHEMA)
        if (raw.get("safety") or "").strip():
            return {**common, "status": "要確認", "safety": raw["safety"].strip(), "card": card}
        made = assemble(raw)
        problems = made["problems"]
        if best is None or len(problems) < len(best["problems"]):
            best = {**made, "assemble": assemble, "review": review_reasons(inp, made["result"]),
                    "silence": silence if made["result"].get("contact_stopped") else None}
        if not problems:
            break
    return {**common, "status": "未合格" if best["problems"] else "合格", "card": card, **best}


# ---- 続いている関係の方（今までの型）から、見出しと記号を外す ----
def strip_headings(document: str) -> str:
    doc = re.sub(r"^━+\n.*\n━+\n", "", document, flags=re.M)
    doc = re.sub(r"^◆ 引いたカード ◆\n『.*\n", "", doc, flags=re.M)
    doc = re.sub(r"^◆ 本鑑定では ◆$", "本鑑定では", doc, flags=re.M)
    doc = re.sub(r"^◆.*◆\n", "", doc, flags=re.M)
    return re.sub(r"\n{3,}", "\n\n", doc).strip() + "\n"
