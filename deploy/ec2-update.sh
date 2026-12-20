#!/usr/bin/env bash
# Update existing EC2 deploy: git pull + pip + PM2 restart.
#
# Usage:
#   cd ~/claude_metadata   # or /opt/claude_metadata
#   bash deploy/ec2-update.sh

set -euo pipefail

APP_NAME="${APP_NAME:-claude-pdf-metadata}"
BRANCH="${BRANCH:-main}"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${APP_DIR}"

echo "==> Updating in ${APP_DIR}"

if [[ -d .git ]]; then
  git fetch origin
  git checkout "${BRANCH}"
  git pull --ff-only origin "${BRANCH}"
else
  echo "WARNING: not a git repo — skipping pull"
fi

# shellcheck disable=SC1091
source .venv/bin/activate
pip install -r requirements.txt

pm2 restart "${APP_NAME}"
pm2 save

echo "==> Updated. Logs: pm2 logs ${APP_NAME}"
