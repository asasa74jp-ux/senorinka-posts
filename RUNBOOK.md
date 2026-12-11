# RUNBOOK — 運用手順

## 現状のステータス

| 項目 | 状態 |
| --- | --- |
| ドラフト生成（チャット表示） | 稼働中 |
| SocialData API（自分・競合の数値取得） | 接続済み。ただし2026-11-24時点で残高切れ（HTTP 402 Insufficient balance）。本人のチャージ待ち |
| Typefully API（予約投稿アップロード） | 接続済み（2026-11-23確認。せのりんか social set 327587。ClaudeはX担当、Threadsは本人がMuseで運用） |
| 毎朝のトレンドレポート | 定期タスク（毎朝9時JST）→ `reports/YYYY-MM-DD.md`（mainブランチ） |
| 翌日分ドラフト | 定期タスク（毎晩20時JST）→ 2本 → スマホ通知 → 本人承認 → Xへ予約 |

接続できない回は、①〜③・⑤〜⑥を省略し、④の提案（ドラフト作成）→⑦の人間承認→**本人が手動でXにコピペ投稿**、という運用になる。

## 接続を有効にする手順（本人がやること）

1. SocialData（https://socialdata.tools）でアカウント作成しAPIキーを取得する
2. Typefully（https://typefully.com）でアカウント作成しAPIキーを取得する（無料枠あり）
3. このプロジェクトが動いているClaude Code on the webの環境設定（Web UI）で、
   - ネットワークポリシーに `api.socialdata.tools` と `api.typefully.com` への通信を許可する項目を追加する
   - 環境変数 `SOCIALDATA_API_KEY` と `TYPEFULLY_API_KEY` を設定する（**絶対にAPIキーをgitにコミットしない・チャットに貼らない**。環境変数として設定する）
4. 設定後、次回のセッションでこのRunbookの手順①〜⑦がフルで動くようになる

## 日次ルーティン（8ステップ）

```
① fetch      python3 scripts/fetch_today.py     … 自分の数字+競合の数字を取得（SOCIALDATA_API_KEY必須）
①.5 analyze  data/YYYY-MM-DD.json の監視アカウント投稿から、閲覧数上位1〜3本をAI(Claude)が読んで
              構造・テクニックを抽出し、banks/format_bank.md の「外部の型メモ」に書き足す。
              「個人情報・誹謗中傷の禁止」「権威づけは実績ベースのみ」等の安全ルールは通常の反映プロセスと同様に適用する。
              明確に新しい型だと判断できるものは writer_rules.md の構文パターンに正式追加してよいが、
              その場合はこのステップ内で完結させず、本人にチャットで一言報告してから追加する
② report     python3 scripts/daily_report.py    … 成績表を出す(合格線・型別スコア・競合TOP)
③ check      python3 scripts/pre_draft_check.py … テーマ疲労・強ワードのクールダウンを確認（APIなしでも drafts/ の履歴だけで動く）
④ 提案       writer_rules.md に沿って5本のドラフトを作成し、チャットに全文表示する
⑤ ドラフト    決まった案を drafts/YYYY-MM-DD_HHMM_名前_案.txt に保存する
⑥ 検査       python3 buzz_check.py drafts/<ファイル>  … 機械チェック(字数・段数・NG・AI感)
⑦ 承認→アップ 本文全文を人間（本人）が見て明示的に承認する。
              承認後、APIが接続済みなら python3 scripts/upload_to_typefully.py drafts/<ファイル> で予約アップ。
              未接続なら、このままチャットからコピペして本人が手動投稿する。
```

**①.5について**: これは`fetch_today.py`が返す生データ（投稿本文＋数値）をAIが毎回読んで判断するステップで、Pythonスクリプトでは自動化していない（構文の解析は数値処理ではなく読解・判断が必要なため）。SocialData API未接続の間はこのステップ自体が実行できず、これまで通り「本人がポストを貼ってくれたら分析する」手動フローが唯一の反映経路になる。

## 承認について（重要）

- 「いいね」「OK」だけでなく、投稿の**全文を提示した上での承認**を得ること。概要だけの承認でアップロードに進まない。
- Typefully接続後は、承認された時点から予約時刻の公開までは自動で進み、公開の瞬間に人の目は入らない。これは本人が明示的に合意した運用（2026年8月時点）。

## Threads・Instagramのデータ（2026-12-11〜）
- museちゃんが毎日、Notion「せのりんか 経営ノート」のデータベース「Threads・Instagram 伸びた投稿データ（museちゃん収集）」に伸びた投稿をためる（見るだけ。いいね・フォロー・投稿はしない）。指示文は同ページ内「museちゃんへの指示文｜Threads・Instagramの毎日収集」
- 朝9時のトレンドレポート（手順6.7）がこのデータベースを読み、型の評価と各アカウント向けの1行目案をレポートに書く。使った行は「Claude使用済み」にチェック
- 投稿の予約はClaudeがTypefullyで行う（ThreadsはTypefully連携が直るまで本人が手動、InstagramはTypefully非対応のため手動）
