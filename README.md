# btc-trend — BTC/JPY 日足トレンドフォロー（フェーズ1: ドライラン）

bitbank現物 BTC/JPY を、日足のドンチャン・ブレイクアウト合成で「全額買い持ち or 現金」に切り替える仕組み。
**AIは使わない**。1日1回動くルールベースのPythonスクリプトだけ（実行は GitHub Actions）。レバレッジ・ショート・ナンピン・グリッドはしない。
フェーズ1では**お金もAPIキーも使わない**（ペーパートレードのみ）。

## ルール（固定済み）
- 各サブシグナル（N = 20 / 55 / 100日）: 終値が「直近N日の高値」を上抜けたら買い、終値が「直近N/2日の安値」を下抜けたら手仕舞い。
- 合成: 3つのサブシグナルの平均。**平均 ≥ 0.5（3つ中2つ以上がロング）なら全額買い持ち、それ未満なら全額現金**（二択=本番メイン）。
- 判定は1日1回。bitbankの日足は **UTC 0:00（= 日本時間 9:00）に確定**するので、JST 9:10に判定して成行で約定する想定。
- コスト想定: テイカー0.10%（メイカー0%だが成行前提）＋スリッページ0.10% = 片道0.20%。最小注文 0.0001 BTC。

## ファイル
| ファイル | 役割 |
|---|---|
| `fetch_data.py` | bitbank公開APIから日足を年ごとに取得 → `data/btc_jpy_1day.csv` |
| `strategy.py` | シグナル計算（backtestとbotで共通） |
| `backtest.py` | バックテスト → `results/backtest_report.md`, `equity_chart.png` |
| `bot.py` | ドライラン実行（取得→鮮度チェック→判定→ペーパー売買→ログ） |
| `notify.py` | ログ、任意の Webhook、Actions 上では失敗・STALE の GitHub Issue |
| `watchdog.py` | デッドマンスイッチ（最終正常実行が30時間超なら警告） |
| `run_daily.sh` / `crontab.example` / `env.sh.example` | 手元 cron 用（本番は GitHub Actions） |
| `.github/workflows/paper-trade.yml` | 毎日のドライラン。state/logs を main に戻す |
| `.github/workflows/watchdog.yml` | デッドマンスイッチ（30時間） |
| `.github/workflows/ci.yml` | `--live` が拒否されること、watchdog、人工 STALE |
| `.github/workflows/alert-fire-test.yml` | P3 の通知発火テスト（`.github/alert-test/**` の push） |
| `.github/workflows/weekly-report.yml` | 月曜 00:30 UTC の週次報告 |
| `weekly_report.py` | 週次報告（ルールベース） |
| `docs/acceptance_criteria.md` | 合格・停止の v1（改訂しない） |
| `docs/stop_conditions_notes.md` | S1〜S5 の解釈メモ（v1 は変えない） |
| `docs/live_execution_design.md` | 実弾の実行場所の DRAFT |
| `docs/ops_log.md` | 発火テストなどの運用記録 |
| `docs/alert_routing.md` | アラートを人に届ける経路 |
| `reports/weekly/` | 週次報告の本文 |
| `state/paper_state.json` | ペーパー口座（現金・BTC・売買履歴） |
| `logs/decisions.jsonl`, `logs/alerts.log`, `logs/cron.log` | 判定ログ／アラート／手元 cron の出力 |

## 使い方
```
python3 fetch_data.py        # 履歴データ更新
python3 backtest.py          # バックテスト再実行
python3 bot.py --check       # 状態を変えずに今日の判定だけ見る
python3 bot.py               # ドライラン（ペーパー口座を更新。同じ足は二重処理しない）
```
バックテストは Actions では走らない。手元で再実行するには numpy / pandas / matplotlib が要る。日次ジョブは標準ライブラリだけで動く。

## ドライランの動き
1. 直近2年の日足を取得し、**未確定の今日の足は捨てる**。
2. 鮮度チェック: 最新の確定足が「昨日(UTC日付)」でなければ `STALE` として**売買せず**アラート（終了コード2）。欠損日・異常値（前日比±50%超など）も同様。
3. 3つのサブシグナル→合成→目標（全額 or 現金）。ticker の気配値＋スリッページ＋手数料でペーパー約定（最小ロット0.0001BTC単位）。
4. `state/paper_state.json` と `logs/decisions.jsonl` を更新。成功すると `state/last_ok.json` に時刻を書く。
5. 例外が起きたら `bot実行失敗` としてアラート（終了コード1）。
6. `last_bar` より後の確定足は、古い順にすべて判定する（取りこぼしのキャッチアップ）。最新の確定足だけ従来どおりティッカーで約定する。それより古い足で売買が出たときだけ、翌足の始値に従来と同じスリッページ 0.10% を載せて約定し、実行時ティッカーで約定した場合の価格と差額も残す。ログにある足と `last_bar` 以前は再判定しない。各行の `run_delay_min` は、実行時刻から「その足の確定（翌 00:00 UTC）+ 10分」を引いた分。`backfilled` はその足が実行時点の最新確定足でなければ true。

## 通知
- 常に `logs/alerts.log` に追記。`ALERT_WEBHOOK_URL` を設定すると Discord / Slack 互換 Webhook にも送信（WARN以上）。未設定でも動く。
- GitHub Actions 上の失敗とデータ異常（ERROR / CRITICAL）は、追加の秘密なしでラベル `alert` の Issue を作り、`hondatakumi9811-beep` を担当にする。届け方は `docs/alert_routing.md`。意図的な `--live` 拒否は Issue にしない。
- `state/halt.json` があるあいだはペーパーも注文しない。消し方は `docs/stop_conditions_notes.md`。
- 必ず通知するもの: **実行失敗**、**データが古い/欠損**、**デッドマンスイッチ（止まったままBTCを持ち続ける事故の検知）**。
- デッドマンスイッチは2段構え: (1) `watchdog.py`（箱の中、30時間超で警告）、(2) `HEALTHCHECK_URL`（healthchecks.io等の外部サービス。pingが途絶えると外から通知。箱ごと止まっても気づける）。

## GitHub Actions（毎日のドライラン）
本番のスケジュールはこのリポジトリの GitHub Actions。手元で動かす例だけ `crontab.example` に残してある。ワークフローが呼ぶのは `python3 bot.py --dry-run` だけで、**`--live` は渡さない**。APIキーも発注もない。

### 日次ペーパートレード（`.github/workflows/paper-trade.yml`）
- **00:10 UTC（日本時間 09:10）** と **00:40 UTC** にドライランする。加えて **01:10 / 03:10 / 06:10 / 09:10 / 15:10 UTC** でも起動する。GitHub のスケジュールは数時間遅れることがあり、遅れた回が取りこぼした足を古い順に埋める。
- すでに判定した足は再判定しない。その回は `state/` も `logs/` も変えないので、コミットは出ない。
- Actions タブの **Run workflow**（`workflow_dispatch`）でも同じドライランを手動実行できる。
- 同時に重ならないよう concurrency group `btc-trend-paper` で待つ（実行中のジョブはキャンセルしない）。
- 権限は **`contents: write`**（state/logs の push）と **`issues: write`**（失敗時の Issue）。
- 終了コードが 0 以外（データが古い `STALE` の **2** を含む）なら、そのジョブを失敗させる。スケジュール実行の失敗は GitHub がメールする（通知が有効な場合。宛先はワークフローを最後に更新した人）。
- `ALERT_WEBHOOK_URL` があれば、失敗・STALE・デッドマンは `notify.py` が Discord / Slack 互換 Webhook に POST する。bot 自身が終了コード 1 / 2 / 3 のとき既に通知するので、ワークフローはそれを二重に送らない。
- 成功時、`HEALTHCHECK_URL` があれば bot がそこに ping する。失敗時は bot が同じ URL の `/fail` へ送る。
- 変わった `state/` と `logs/` は実行ブランチへコミットして push する。スケジュールは **default branch（main）でしか起動しない**ので、日次の状態は main に残る。`github-actions[bot]` の push は新しいワークフロー実行を起こさない。

`PAPER_CAPITAL`（初期 100 万円）は `state/paper_state.json` がまだ無い最初の実行だけで使われる。ファイルができたあとに変えても口座はリセットされない。

### デッドマン監視（`.github/workflows/watchdog.yml`）
- **02:00 UTC（JST 11:00）** と **12:00 UTC（JST 21:00）** に、main にコミットされた `state/last_ok.json` を見る。
- 最終正常実行から **30 時間**を超えていたら終了コード 2 でジョブが失敗し、Webhook があれば `notify.py` が通知する。正常実行の記録が一度も無い場合も失敗する（最初のドライランが state を書くまで）。
- 権限は `contents: read` と `issues: write`。状態は書き換えない。失敗時は Issue も作る。

### 週次報告（`.github/workflows/weekly-report.yml`）
- **月曜 00:30 UTC** に `weekly_report.py` が `reports/weekly/YYYY-Www.md` を書き、main にコミットする。AI は使わない。
- その週の判定、ペーパーと買い持ち、欠落・重複、アラート、v1 セクション2の P1〜P4 の途中状態を書く。

### 通知の発火テスト（`.github/workflows/alert-fire-test.yml`）
- `.github/alert-test/**` を main に push すると、TEST と明記した通知を `notify.py` 経由で送り、人工的に古い足で STALE（終了コード 2）も踏む。本番の `state/` は触らない。

### 任意の Secrets
リポジトリの **Settings → Secrets and variables → Actions** に置く。未設定でもドライランは動く。値はコミットしない（`.gitignore` は `env.sh` / `.venv` / `__pycache__`）。

| Secret | いつ使うか |
|---|---|
| `ALERT_WEBHOOK_URL` | 失敗・STALE・デッドマン・state の push 失敗を Discord 互換 Webhook へ。WARN 以上だけ。未設定なら `logs/alerts.log` のみ |
| `HEALTHCHECK_URL` | 成功時に ping（例: healthchecks.io）。失敗時は `/fail`。箱ごと止まっても外から気づくためのもの |

売買のたびに Webhook へ流したい場合は、ワークフローに `NOTIFY_TRADES=1` を足す（既定では売買はログのみ。INFO は Webhook に出ない）。

### state を push するには
`GITHUB_TOKEN` に contents の書き込みが要る。ワークフロー側は `permissions: contents: write` にしてある。リポジトリ設定が読み取り専用だと push でジョブが失敗する。

**Settings → Actions → General → Workflow permissions** を **Read and write permissions** にする。

### 公開リポジトリは 60 日でスケジュールが止まる
GitHub は **公開リポジトリで 60 日間アクティビティがない**と、スケジュールされたワークフローを自動で止める（状態 `disabled_inactivity`）。スケジュール実行そのものはアクティビティにならない。このボットは毎日 `state/` と `logs/` を main にコミットするので、その push がアクティビティになり、60 日のカウントをリセットする。止まるとコミットも止まる。そのときは Actions タブで該当ワークフローを **Enable workflow** し直す。

### ライブトレードは無効
`python3 bot.py --live` はフェーズ1では **必ず終了コード 3 で拒否**される。CI（`.github/workflows/ci.yml`）がそのことを毎回確認する。ワークフローにライブ用の入力は無い。

## ライブにする前に（フェーズ2）
`python3 bot.py --live` は現状 **必ず拒否**される。ライブ化には: たくみくんの明示GO、投入額の決定、bitbankの**取引のみ・出金権限なし**のAPIキー、
`BITBANK_API_KEY` / `BITBANK_API_SECRET` / `BITBANK_LIVE_CONFIRM=YES_REAL_MONEY` と `--live` の全部が必要。発注部分（private API）はその時に実装して少額で検証する。このリポジトリの Actions ではそれを行わない。

## 注意
バックテストは過去の話で将来を保証しない。最大ドローダウンは-60%級（買い持ちは-83%）になり得る。結果は `results/backtest_report.md` を参照。
