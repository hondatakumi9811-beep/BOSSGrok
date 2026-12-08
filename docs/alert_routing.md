# アラートを人に届ける

- 日付: 2026-12-08
- 秘密はこのリポジトリに書かない。`ALERT_WEBHOOK_URL` もここでは設定しない。

## 採用した経路

ラベル `alert` の Issue を作り、**`hondatakumi9811-beep` を担当にする**。担当が付くイベントを、このリポジトリのリスナーが受け、Grok Bot のルーチン **「BOSSGrokアラートを人に届ける」** が次の宛先にメールする。

- boss9811@muse.ai
- hondatakumi9811@gmail.com

Issue を作っただけでは、所有者の Gmail には届かなかった（発火テストの Issue #2 と #3）。届けるのは担当の付け外しである。

同じ標題の open issue がすでにあるときは、新規にはせずコメントを足す。担当が既に付いているときは一度外してから付け直し、`issue-assigned` がもう一度発火するようにする。ラベル `alert` はそのまま残す。

意図的な `--live` 拒否（終了コード 3）は Issue にしない。

## 任意の Webhook（選択肢 A）

`ALERT_WEBHOOK_URL` が空でなければ、WARN 以上の通知で JSON を POST する。ボットの常設エンドポイントを後から足すときの受け口は、この URL のままにする。中身は次のフィールドである。

| フィールド | 内容 |
|---|---|
| `level` | INFO / WARN / ERROR / CRITICAL |
| `kind` | `test` / `stale` / `watchdog` / `halt` / `failure` / `delay` |
| `bar` | 判定足（分かるとき。無ければ null） |
| `message` | 本文 |
| `run_url` | その Actions 実行の URL（手元実行なら空） |
| `repo` | `owner/name`（手元なら空） |

Discord や Slack が読める `content` と `text` も同じ POST に入れる。URL が空なら送らない。値は Actions の Secret に置く。このファイルやコミットには置かない。

## Discord（選択肢 B）

Discord の Webhook URL を `ALERT_WEBHOOK_URL` に入れれば、上の POST をそのまま受け取れる。サーバー側で Webhook を作り、その URL を Secret にする作業が要る。

**Discord は必須ではない。** 担当の付け外しでメールが届く。Webhook は、ボットのエンドポイントや Discord を足したくなったときの追加である。

## 遅れ（当日の判定が来ない）

03:00 UTC（12:00 JST）を過ぎて、その日 00:00 UTC に確定した足（日付は昨日 UTC）の行が `logs/decisions.jsonl` に無ければ、標題 `[遅延] 当日判定未着地 <足の日付>` の Issue を出す。ラベルは `alert`、担当は `hondatakumi9811-beep`。同じ足の open issue が既にあれば作らない（担当の付け直しもしない）。

起動は `0 3 * * *` と、デッドマン監視の各実行（cron 自体が遅れても、03:00 UTC を過ぎていれば同じ確認をする）。Watchdog の 30 時間は変えない。この Issue は **遅れの記録** であり、キャッチアップを止める理由ではない。実アラートが一度は発火したことの確認には数える。

## ワークフロー側

失敗と STALE を Issue にするワークフローは `issues: write` を持つ。日次ペーパートレード、デッドマン監視、通知発火テストがそれである。
