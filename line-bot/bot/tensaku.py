"""できあがった無料鑑定書を、お客様に送る前に一度添削する（せのりんか専用・無料鑑定添削）。

下書き → 添削（Claudeが8つの基準で見て、直した全項目を返す） → 同じテンプレートに差し込み直す → チェック
  → せのりんかさんが読んで「送付する」にしたときだけ送る（ここは今までと同じ）。

・糸よみアプリ経由（糸よみ版の型）と、公式LINEの直接回答（今までの型）の両方に使う
・固定文・カード・星の計算は変えない。AIが直せるのは、もともとAIが書く項目だけ
・添削がうまくいかないとき、チェックに通らないときは、下書きのまま残す（鑑定書が無くなることはない）
・添削の指示文と成約例のまとめは、Notionの非公開ページ「せのりんかBot 鑑定書添削ルール」から読む
"""

from __future__ import annotations

import json
import logging
import re
import unicodedata

from . import aisho
from . import itoyomi_kantei as ito
from . import kantei as base
from .stars import SIGNS

log = logging.getLogger(__name__)

SETTING = "鑑定書の添削"
RECIPE_TITLE = "せのりんかBot 鑑定書添削ルール"
RECIPE_FILES = ["tensaku_prompt.txt", "tensaku_cases.txt"]
MAX_TRIES = 2  # 添削は1回＋やり直し1回
MESSAGE = "上の下書きを添削し、直した全項目と、添削の結果をJSONで書いてください。"
CRITERIA = {
    "feeling": "奥の感情", "letter": "手紙の温かさ", "stars": "星からの人物像", "answer": "一番の問いへの答え",
    "gap": "望む未来との差", "rhythm": "緩急", "paid": "本鑑定の価値", "honest": "断定・不安・作り話なし",
}
VERDICTS = ["送信OK", "微修正", "要修正"]
HUMAN_CHECKS = ["お相手に家庭がある可能性", "18歳未満の可能性", "命・安全", "健康・妊娠", "お金・詐欺・法律",
                "強い不安・自分を強く責めている", "相談文の意味が二通りに読める"]
# メモに英語の項目名が出ないように、日本語へ直す
FIELD_NAMES = {
    "situation": "相談のまとめ", "empathy": "共感", "kokoroatari": "心の声", "paid_items": "本鑑定で分かること", "not_your_fault": "あなたは悪くない",
    "client_character": "相談者の性格", "partner_character": "彼の性格", "client_inner": "相談者の内側", "cold_reading": "人物像", "card_meaning": "カードの意味",
    "answer": "結論", "honne": "彼の本音", "silence_reason": "沈黙の理由", "honest": "正直な一言", "future": "望む未来", "cause": "結び目",
    "advice": "心持ち", "encouragement": "励まし", "left_three": "まだお伝えしていない三つ", "cta_hook": "本鑑定への案内",
    "cta_reading": "本鑑定への見立て", "cta_proposal": "本鑑定への案内", "closing": "結び",
    "questions": "冒頭の問い", "kantei_feeling": "鑑定師の気持ち", "other_answers": "残りの質問への答え", "not_yet": "まだ視えていないもの",
}


def schema_for(revised: dict) -> dict:
    text = {"type": "string"}
    return {
        "type": "object",
        "properties": {
            "scores": {"type": "object", "properties": {k: {"type": "string", "enum": ["○", "△", "×"]} for k in CRITERIA},
                       "required": list(CRITERIA), "additionalProperties": False},
            "good": text,
            "points": {"type": "array", "items": text},
            "revised": revised,
            "verdict": {"type": "string", "enum": VERDICTS},
            "human_check": {"type": "array", "items": {"type": "string", "enum": HUMAN_CHECKS}},
        },
        "required": ["scores", "good", "points", "revised", "verdict", "human_check"],
        "additionalProperties": False,
    }


def _numbers(text: str) -> set[str]:
    t = base._nfkc(text).translate(str.maketrans("一二三四五六七八九", "123456789"))
    return set(re.findall(r"\d+", t))


def extra_checks(result: dict, inp: dict, stars: dict, card: dict | None, new_style: bool) -> list[str]:
    """相談文に無い数字や、計算していない星、引いていないカードが混ざっていないか。"""
    problems = []
    text = base._nfkc("\n".join("\n".join(v) if isinstance(v, list) else str(v)
                                for k, v in result.items() if k not in ("safety", "contact_stopped", "review_reasons")))
    told = _numbers("\n".join([inp["consult"], inp["pain"], inp["wish"]]))
    made = [m.group(0) for m in re.finditer(r"(\d+)(?:年|[かヶカケ]月|週間|日|回|歳|人)", text)
            if m.group(1) not in told | {"1", "2"}]
    if made:
        problems.append(f"相談文に無い数字があります：{'、'.join(dict.fromkeys(made))}")
    for key, who in (("client_character", f"{inp['name']}様は"), ("partner_character", f"{inp['partner']}は")):
        if str(result.get(key) or "").startswith(who):  # すぐ前の行が「〇〇様は太陽が…」なので
            problems.append(f"{key} が「{who}」で始まっています（前の行と続くので、別の書き出しにしてください）。")
    if not new_style:  # 糸よみ版は、星の名前をAIに書かせないチェックがもともとある
        known = {who[s].replace("あたり", "") for who in (stars["client"], stars["partner"]) for s in ("太陽", "月") if s in who}
        wrong = [s for s in SIGNS if s in text and s not in known] + [s for s in ("水星", "金星", "火星") if s in text]
        if wrong:
            problems.append(f"書かないことになっている星・星座の名前があります：{'、'.join(wrong)}")
    drawn = card["name"] if card else ""
    others = [c for c in base.DECK if "の" in c and c != "運命の輪" and re.search(re.escape(c) + r"(?!\d)", text) and c != drawn]
    if others:
        problems.append(f"引いていないカードの名前があります：{'、'.join(others)}")
    return problems


# 続くと機械が書いたように見える言い方と、鑑定書全体で使ってよい回数
OVERUSED = {"ではなく": 2, "かもしれません": 1, "可能性": 2, "のでしょう": 2, "思います": 1, "からこそ": 2,
            "ではないでしょうか": 1, "静かに": 2, "そっと": 1, "心の奥": 2}
COMMA_OK = ("では、", "けれど、", "でも、", "ただ、", "だから、", "そして、", "それなのに、", "それでも、", "その一方で、")


def style_notes(result: dict) -> list[str]:
    """読点の打ちすぎと、機械が書いたような言い回し（不合格にはせず、やり直しのときに直してもらう）。"""
    text = "\n".join("\n".join(v) if isinstance(v, list) else str(v)
                     for k, v in result.items() if k not in ("safety", "contact_stopped", "review_reasons"))
    notes, choppy = [], []
    for sentence in (x.strip() for x in re.split(r"(?<=[。！？])|\n", text)):
        body = next((sentence[len(w):] for w in COMMA_OK if sentence.startswith(w)), sentence)
        count = body.count("、")
        # 読点が3つ以上、短い文に2つ以上、または5字以下の切れ端のあとに打っている文
        if count >= 3 or (count == 2 and len(body) < 40) or (count and len(body) < 30 and body.index("、") <= 5):
            choppy.append(f"「{sentence[:24]}」")
    if choppy:
        notes.append(f"読点が多く、途切れて読める文があります：{'、'.join(choppy[:6])}")
    many = [f"「{w}」{text.count(w)}回" for w, limit in OVERUSED.items() if text.count(w) > limit]
    if many:
        notes.append(f"同じ言い方が続いて、機械が書いた文に見えます：{'、'.join(many)}")
    ends = [m[-4:] for m in re.findall(r"[^。！？\n]+(?=[。！？])", text)]
    if any(a == b == c for a, b, c in zip(ends, ends[1:], ends[2:])):
        notes.append("同じ語尾の文が3つ続いています。")
    elif any(all(e.endswith("ます") for e in three) for three in zip(ends, ends[1:], ends[2:])):
        notes.append("「ます」で終わる文が3つ続いています。「です」「でしょう」などを自然に混ぜてください。")
    periods = re.findall(r"\d+(?:か月|ヶ月|カ月|週間|年間|日間)", unicodedata.normalize("NFKC", text))
    again = [f"「{p}」{periods.count(p)}回" for p in dict.fromkeys(periods) if periods.count(p) > 2]
    if again:
        notes.append(f"同じ期間の話をくり返しています（2回までにする）：{'、'.join(again)}")
    reason = str(result.get("silence_reason") or "")
    if reason and "考えられ" not in reason and "視え" not in reason and "ところがあります" not in reason:
        notes.append("沈黙の理由は、最初に「こんな心の動きが考えられます。」と添えて、彼の気持ちを事実のように言い切らないでください。")
    return notes


def stars_text(stars: dict[str, str], materials: dict) -> str:
    """添削のときに渡す星の材料。太陽と月は星座名つき、ほかの星は性質だけ（文に名前を書かせないため）。"""
    lines = []
    for star, sign in stars.items():
        trait = materials.get((star, sign.replace("あたり", "")), "")
        if trait:
            lines.append(f"- {star}（{sign}）：{trait}" if star in ("太陽", "月") else f"- {star}：{trait}")
    return "\n".join(lines) or "なし（星の話は足さない）"


def build_system(out: dict, inp: dict, stars: dict, recipe: dict, guide: dict, route: str) -> str:
    new_style = out.get("style") == "糸よみ版"
    materials = ito.parse_materials(recipe.get("star_materials.txt", ""))
    card, silence = out.get("card"), out.get("silence")
    pair = aisho.pair_material(stars.get("pair_keys") or [], materials)
    age = stars.get("client_age")
    values = {
        "route": route, "form": "糸よみ版の型" if new_style else "カード1枚の型", "relation_type": out["relation"],
        "name": inp["name"], "partner": inp["partner"], "consult": inp["consult"], "pain": inp["pain"], "wish": inp["wish"],
        "client_materials": stars_text(stars["client"], materials),
        "partner_materials": stars_text(stars["partner"], materials),
        "pair_material": pair,
        "card": f"「{card['name']}」の{card['position']}" if card else "なし（引いていない）",
        "silence_name": silence["name"] if silence else "なし",
        "under_18": "はい" if age is not None and age < ito.ADULT_AGE else "いいえ",
        "length": (f"固定文と改行を入れた鑑定書全体で{ito.TOTAL_RANGE[0]}〜{ito.TOTAL_RANGE[1]}字（今は{out['chars']}字）。上限は超えない。直すときは文を足したぶん必ずほかを削り、今より長くしない" if new_style
                   else f"cta_reading と cta_proposal を除いた項目の合計で1400〜1700字（今は{out['chars']}字）"),
        "problems": "\n".join(f"- {p}" for p in out["problems"] + out["warnings"] + style_notes(out["result"])) or "なし",
        "field_rules": recipe["itoyomi_prompt.txt" if new_style else "prompt.txt"],
        "writing_rules": recipe["free_reading_writing_rules.md"], "fb_rules": recipe["fb_rules.md"],
        "voices": recipe["client_voices.md"], "cases": guide["tensaku_cases.txt"],
        "document": out["document"], "draft": json.dumps(out["result"], ensure_ascii=False, indent=1),
    }
    flow = materials.get(("沈黙", silence["name"]), "なし") if silence else "なし"
    values["field_rules"] = base.fill_vars(values["field_rules"], {
        **values, "silence_type": values["silence_name"], "silence_flow": flow,
        **({} if new_style or not card else {"card": card["name"], "position": card["position"]})})
    system = base.fill_vars(guide["tensaku_prompt.txt"], values)
    if pair != "なし":
        system += f"\n\n## お二人の相性の材料（下書きがこれをもとに書いた文は残してよい。星の名前は書かない）\n{pair}"
    return system


def edit(out: dict, inp: dict, stars: dict, recipe: dict, guide: dict, ask, route: str) -> dict:
    """下書き out（kantei／itoyomi_kantei の結果）を添削して返す。直しきれなければ下書きの文章のまま返す。"""
    new_style = out.get("style") == "糸よみ版"
    draft, assemble = out["result"], out["assemble"]
    schema = schema_for(ito.SCHEMA if new_style else base.OUTPUT_SCHEMA)
    system = build_system(out, inp, stars, recipe, guide, route)
    best, review, problems, notes = None, None, [], []
    checks = list(out.get("review") or [])
    for _ in range(MAX_TRIES):
        try:
            review = ask(system, problems + notes, schema, MESSAGE)
        except Exception:
            if best is None or best["problems"]:
                raise
            log.warning("言い回しのやり直しに失敗したので、1回目の添削を使います")
            break
        checks += [str(r).strip()[:60] for r in review["human_check"] if str(r).strip()]
        revised = {**draft, **review["revised"]}
        if (revised.get("safety") or "").strip():  # 下書きは残し、人の目で確かめてもらう
            checks.insert(0, "命や安全に関わる内容の可能性（添削で気づきました）")
            best = None
            break
        for k in ("contact_stopped", "review_reasons"):  # 分かれ道の判定は、添削では変えない
            if k in draft:
                revised[k] = draft[k]
        made = assemble(revised)
        problems = made["problems"] + extra_checks(made["result"], inp, stars, out.get("card"), new_style)
        notes = style_notes(made["result"])
        if best is None or (len(problems), len(notes)) < (len(best["problems"]), len(best["notes"])):
            best = {**made, "problems": list(problems), "notes": notes, "edit": review}
        if not problems and not notes:
            break
    report = {"before": out["document"], "scores": (best or {}).get("edit", review)["scores"],
              "good": (best or {}).get("edit", review)["good"], "used": False, "verdict": "要修正"}
    merged = {**out, "review": list(dict.fromkeys(checks))}
    if best and len(best["problems"]) <= len(out["problems"]):
        done, left = best.pop("edit"), best.pop("notes")
        merged |= best
        merged["status"] = "未合格" if best["problems"] else "合格"
        report |= {"used": True, "points": done["points"][:3] + [f"読み直してほしい所：{n}" for n in left],
                   "verdict": "要修正" if best["problems"] else done["verdict"]}
    elif best is None:
        report["points"] = ["命や安全に関わる内容の可能性があるので、文は直していません。送る前に必ず確かめてください。"]
    else:
        report["points"] = (["添削した文がチェックに通らなかったので、下書きのままにしています。"]
                            + [f"通らなかった所：{p}" for p in problems[:2]])
    if merged["review"]:
        report["verdict"] = "人の確認が必要"
    return {**merged, "tensaku": report}


def _japanese(text: str) -> str:
    return re.sub("|".join(sorted(FIELD_NAMES, key=len, reverse=True)), lambda m: FIELD_NAMES[m.group(0)], text)


def memo_lines(report: dict) -> list[str]:
    weak = [f"{label}{report['scores'].get(k, '')}" for k, label in CRITERIA.items() if report["scores"].get(k) != "○"]
    lines = [f"【添削{'済み' if report['used'] else 'できず・下書きのまま'}】判定：{report['verdict']}"
             + "（送るには、読んでから「送付する」にしてください）"]
    lines += [f"・{_japanese(p)[:120]}" for p in report["points"]]
    if report["good"].strip():
        lines.append(f"・残した良い所：{_japanese(report['good'].strip())[:80]}")
    lines.append("・下書きで弱かった所：" + ("、".join(weak) if weak else "なし（8つの基準すべて○）"))
    return lines
