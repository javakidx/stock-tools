#!/usr/bin/env bash
# Beanstalk 在「實例停止前 / 部署新版本前」執行此鉤子。
# 在這裡把本機 SQLite 資料庫的一致快照上傳到 S3，避免重新部署時資料遺失。
#
# 注意：這是「結束時上傳」的可靠版本（比 in-process atexit 可靠），但仍只適用於
# 單一實例環境；多實例會互相覆蓋，需改用 RDS。
set -euo pipefail

APP_DIR="/var/app/current"
cd "$APP_DIR"

# 使用平台建立的虛擬環境 Python（若不存在則退回系統 python3）
PY="/var/app/venv/*/bin/python"
# shellcheck disable=SC2086
PY=$(ls $PY 2>/dev/null | head -n1 || true)
[ -z "$PY" ] && PY="$(command -v python3)"

echo "[prestop] uploading stock_data.db to S3 ..."
"$PY" s3_sync.py upload || echo "[prestop] upload failed (continuing shutdown)"
