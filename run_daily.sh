#!/bin/bash
# 手元の cron 用ラッパー（ドライラン）。GitHub Actions は終了コードを取るため bot.py を直接実行する。
# ライブでは使わない。
cd "$(dirname "$0")" || exit 1
mkdir -p logs
[ -f ./env.sh ] && . ./env.sh      # ALERT_WEBHOOK_URL / HEALTHCHECK_URL などを書く(権限600)。APIキーはここに書かない(フェーズ1)
/usr/bin/env python3 bot.py --dry-run >> logs/cron.log 2>&1
