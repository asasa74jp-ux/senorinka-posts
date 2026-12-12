#!/usr/bin/env python3
"""せのりんかの投稿を「1万インプ以上／未満」に分ける（2026-12-12 本人ルール）。

本人ルール:
- 1万インプに届かなかった型は、続けない。
- 1万インプ以上の投稿は、どこがよかったかを分析して、その型を続ける。
- 1万未満の型の代わりに、競合の5万インプ以上の投稿の構造を借りて作り直す。

使い方:
    python3 scripts/impression_gate.py            # 直近14日
    python3 scripts/impression_gate.py --days 21
    python3 scripts/impression_gate.py --handle jinjivp --days 21   # スピ沼ちゃん
結果は標準出力と data/impression_gate.json に出す。

判定のきまり:
- 投稿から48時間たったものだけ判定する（それより新しいものは「判定待ち」）。
- 朝6:30の星座ランキング（［M/D｜…｜星座ランキング］で始まるもの）は、
  毎日の定番枠として別に集計する（1万基準の判定からは外し、数字だけ出す）。
- リプ・リポストは除く。
"""
import argparse
import datetime as dt
import json
import os
import re
import sys
import urllib.request

API = "https://api.socialdata.tools"
JST = dt.timezone(dt.timedelta(hours=9))
THRESHOLD = 10_000


def get(path, key):
    req = urllib.request.Request(API + path, headers={"Authorization": f"Bearer {key}", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=14)
    ap.add_argument("--handle", default="senorinka", help="senorinka / jinjivp（スピ沼ちゃん）/ かねみちゃんのID")
    ap.add_argument("--out", default=None, help="結果JSONの保存先（既定 data/impression_gate_<handle>.json）")
    args = ap.parse_args()
    HANDLE = args.handle
    key = os.environ.get("SOCIALDATA_API_KEY")
    if not key:
        print("SOCIALDATA_API_KEY がありません。判定できません。")
        sys.exit(1)

    uid = get(f"/twitter/user/{HANDLE}", key)["id_str"]
    now = dt.datetime.now(dt.timezone.utc)
    since = now - dt.timedelta(days=args.days)
    tweets, cursor = {}, ""
    for _ in range(8):
        data = get(f"/twitter/user/{uid}/tweets" + (f"?cursor={cursor}" if cursor else ""), key)
        batch = data.get("tweets", [])
        newest_in_batch = None
        for t in batch:
            if t.get("retweeted_status") or t.get("in_reply_to_status_id_str"):
                continue
            created = dt.datetime.fromisoformat(t["tweet_created_at"].replace("Z", "+00:00"))
            if not t.get("pinned") and (newest_in_batch is None or created > newest_in_batch):
                newest_in_batch = created
            if created < since:
                continue  # 固定ポストなど古いものは数えない
            tweets[t["id_str"]] = (created, t)
        cursor = data.get("next_cursor")
        # ページ内のいちばん新しい投稿まで期間外になったら終わり（固定ポストで止まらないようにする）
        if (newest_in_batch is not None and newest_in_batch < since) or not cursor or not batch:
            break

    ranking_re = re.compile(r"^［\d+/\d+｜.*星座ランキング］")
    out = {"checked_at": now.astimezone(JST).isoformat(), "days": args.days, "over": [], "under": [], "pending": [], "morning_ranking": []}
    for created, t in sorted(tweets.values(), key=lambda x: x[0], reverse=True):
        text = t.get("full_text") or t.get("text") or ""
        row = {
            "posted_jst": created.astimezone(JST).strftime("%Y-%m-%d %H:%M"),
            "views": t.get("views_count") or 0,
            "likes": t.get("favorite_count") or 0,
            "bookmarks": t.get("bookmark_count") or 0,
            "first_lines": " / ".join([l for l in text.splitlines() if l.strip()][:3])[:120],
            "url": f"https://x.com/{HANDLE}/status/{t['id_str']}",
        }
        if ranking_re.match(text):
            out["morning_ranking"].append(row)
        elif now - created < dt.timedelta(hours=48):
            out["pending"].append(row)
        elif row["views"] >= THRESHOLD:
            out["over"].append(row)
        else:
            out["under"].append(row)

    os.makedirs("data", exist_ok=True)
    with open(args.out or f"data/impression_gate_{HANDLE}.json", "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)

    def show(title, rows):
        print(f"\n## {title}（{len(rows)}本）")
        for r in sorted(rows, key=lambda r: -r["views"]):
            print(f"- {r['posted_jst']}｜{r['views']:,} views｜保存{r['bookmarks']}｜{r['first_lines']}")

    print(f"# @{HANDLE} 1万インプ判定（直近{args.days}日・{out['checked_at'][:16]}）")
    show("1万以上（続ける型。どこがよかったか分析する）", out["over"])
    show("1万未満（この型は続けない）", out["under"])
    show("判定待ち（投稿から48時間未満）", out["pending"])
    mr = out["morning_ranking"]
    if mr:
        vs = sorted(r["views"] for r in mr)
        print(f"\n## 朝6:30の星座ランキング（別集計）: {len(mr)}本、中央値 {vs[len(vs)//2]:,}、最大 {vs[-1]:,}")


if __name__ == "__main__":
    main()
