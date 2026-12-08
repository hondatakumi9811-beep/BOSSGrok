# 外部 cron から日次ワークフローを起動する仕様

- 日付: 2026-12-08
- 状態: **次の手段**。キャッチアップ、追加の UTC スケジュール、03:00 UTC の遅れ Issue で足りるあいだは使わない。
- トークンを作るのはたくみくんの手作業。このリポジトリにはトークンも秘密も置かない。

## いつ使うか

GitHub の `schedule` は 7〜13 時間遅れることがあり、2026-12-08 は 18:55 JST 時点で当日の日次実行が始まっていなかった。bot は `last_bar` より後の確定足を古い順に埋めるので、遅れても足は落ちない。それでも「00:10 UTC の直後に動かしたい」なら、外部の cron から `workflow_dispatch` を叩く。

`paper-trade.yml` には `workflow_dispatch` が既にある。追加はしない。

## 呼び方

毎日およそ **00:05 UTC** に、次を POST する。

```
POST https://api.github.com/repos/hondatakumi9811-beep/BOSSGrok/actions/workflows/paper-trade.yml/dispatches
Authorization: Bearer <PAT>
Accept: application/vnd.github+json
Content-Type: application/json

{"ref": "main"}
```

例: cron-job.org のジョブ。時刻は 00:05 UTC。失敗しても GitHub 側の 00:10 以降のスロットとキャッチアップが残る。

## トークン

- 種類: fine-grained PAT（このリポジトリ **hondatakumi9811-beep/BOSSGrok** だけ）。
- 権限: **Actions: Read and write** のみ。Contents も Issues も付けない。
- 期限: 作るときに期限を切る（長くても 90 日。切れたら作り直す）。
- 置き場: **外部サービス（cron-job.org など）の秘密欄だけ**。チャット、メール、このリポジトリ、`env.sh` には置かない。
- 無効化: GitHub の Settings → Developer settings → Personal access tokens でそのトークンを Revoke する。外部サービスのジョブも止める。

## やらないこと

この仕様だけではトークンを作らない。1〜3（キャッチアップ、追加 cron、遅れ Issue）で足りなくなったとたくみくんが判断してから作る。
