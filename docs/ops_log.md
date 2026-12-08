# 運用ログ

合格基準 v1 は変えない。ここは実施の記録だけ。

## 2026-12-08 P3 通知発火テスト

P3発火テスト: 成功

Discord の Webhook は未設定。失敗と STALE は GitHub Actions 上でラベル `alert` の Issue を作る経路で確認した。`ALERT_WEBHOOK_URL` は空のままでもこの経路は動く。

- 試験の内容: `notify.alert` に標題 `TEST: 通知経路の発火テスト` を渡した。続けて、10日前で終わる人工の日足を `--data-file` で渡し、`BTC_TREND_HOME` をランナーの一時ディレクトリにして `bot.py --dry-run` を実行した。終了コードは 2（STALE）。リポジトリの `state/` と `logs/decisions.jsonl` は変わっていない。
- 作成された TEST Issue: https://github.com/hondatakumi9811-beep/BOSSGrok/issues/2 （閉じた）
- 同じ試験の人工 STALE Issue: https://github.com/hondatakumi9811-beep/BOSSGrok/issues/3 （閉じた。市場データの異常ではない）
- Issue を作成した実行: https://github.com/hondatakumi9811-beep/BOSSGrok/actions/runs/47974595604
- Issue を閉じた実行: https://github.com/hondatakumi9811-beep/BOSSGrok/actions/runs/47974742829
- `bot.py --live` は終了コード 3 のまま。売買ロジックは変えていない。

## 2026-12-08 担当付きの発火テスト

P3発火テスト: 成功

Issue だけでは Gmail に届かなかったため、`alert` の Issue を作るときに `hondatakumi9811-beep` を担当にするようにした。担当イベントをルーチン「BOSSGrokアラートを人に届ける」がメールする。

- TEST Issue: https://github.com/hondatakumi9811-beep/BOSSGrok/issues/4
- 作成: 2026-12-08 03:20:30 UTC。担当: hondatakumi9811-beep。
- クローズ: 2026-12-08 03:22:31 UTC（作成から約2分。リスナーが拾う時間を空けた）。
- 実行: https://github.com/hondatakumi9811-beep/BOSSGrok/actions/runs/47978024705
- 同じ実行の人工 STALE Issue: https://github.com/hondatakumi9811-beep/BOSSGrok/issues/5 （閉じた。市場データの異常ではない）
- 本番の `state/halt.json` はまだ無い。

## 2026-12-08 遅れアラート

当日 00:00 UTC に確定した足の判定が、03:00 UTC を過ぎても無いときは `[遅延] 当日判定未着地` の Issue を出す。これは遅れの記録であり、復旧（キャッチアップ）を止める理由ではない。実アラートの発火確認には数える。Watchdog の 30 時間閾値は変えていない。

## 停止フラグの再開手順

まだ本番の `state/halt.json` は無い。フラグが付いたあとに再開するときは、次を一つのコミットで行う。

- S3 または S1: `state/halt.json` と `state/failure_streak.json` を削除し、このファイルに理由を書く。
- S2 / S4 / S5: v1 では再開しない。再開するなら v2。

数値の変更はこの手順では行わない。
