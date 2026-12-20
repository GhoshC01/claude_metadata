#!/usr/bin/env bash
# First-time EC2 setup for claude_metadata (PM2 must already be installed).
#
# Usage (recommended):
#   git clone https://github.com/GhoshC01/claude_metadata.git
#   cd claude_metadata
#   bash deploy/ec2-setup.sh
#
# Optional env overrides before running:
#   APP_DIR=/opt/claude_metadata bash deploy/ec2-setup.sh
#   REPO_URL=https://github.com/GhoshC01/claude_metadata.git bash deploy/ec2-setup.sh

set -euo pipefail

REPO_URL="${REPO_URL:-https://github.com/GhoshC01/claude_metadata.git}"
APP_NAME="${APP_NAME:-claude-pdf-metadata}"
APP_PORT="${APP_PORT:-5007}"
BRANCH="${BRANCH:-main}"

# If script is run from inside a clone, use that. Else clone into APP_DIR.
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

if [[ -f "${REPO_ROOT}/main.py" && -f "${REPO_ROOT}/requirements.txt" ]]; then
  APP_DIR="${APP_DIR:-$REPO_ROOT}"
else
  APP_DIR="${APP_DIR:-$HOME/claude_metadata}"
fi

echo "==> App dir: ${APP_DIR}"
echo "==> Repo:    ${REPO_URL} (${BRANCH})"

# --- system packages (Ubuntu/Debian) ---
if command -v apt-get >/dev/null 2>&1; then
  echo "==> Installing OS packages (sudo)..."
  sudo apt-get update -y
  sudo DEBIAN_FRONTEND=noninteractive apt-get install -y \
    git \
    python3 \
    python3-venv \
    python3-pip \
    build-essential \
    libmupdf-dev \
    || true
fi

# --- clone if needed ---
if [[ ! -f "${APP_DIR}/main.py" ]]; then
  echo "==> Cloning repository..."
  mkdir -p "$(dirname "${APP_DIR}")"
  git clone --branch "${BRANCH}" "${REPO_URL}" "${APP_DIR}"
fi

cd "${APP_DIR}"

if ! command -v pm2 >/dev/null 2>&1; then
  echo "ERROR: pm2 not found. Install PM2 first, then re-run this script."
  exit 1
fi

# --- python venv ---
PY=python3
if command -v python3.12 >/dev/null 2>&1; then PY=python3.12
elif command -v python3.11 >/dev/null 2>&1; then PY=python3.11
fi

echo "==> Creating venv with ${PY}..."
${PY} -m venv .venv
# shellcheck disable=SC1091
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt

# --- .env ---
if [[ ! -f .env ]]; then
  echo "==> Creating .env from .env.example"
  cp .env.example .env
  # Bind publicly on EC2 (security group should restrict access)
  if grep -q '^APP_HOST=' .env; then
    sed -i 's/^APP_HOST=.*/APP_HOST=0.0.0.0/' .env
  else
    echo 'APP_HOST=0.0.0.0' >> .env
  fi
  if grep -q '^APP_PORT=' .env; then
    sed -i "s/^APP_PORT=.*/APP_PORT=${APP_PORT}/" .env
  else
    echo "APP_PORT=${APP_PORT}" >> .env
  fi
  echo ""
  echo "IMPORTANT: edit .env and set:"
  echo "  ANTHROPIC_API_KEY=..."
  echo "  API_KEY=..."
  echo "  nano ${APP_DIR}/.env"
  echo ""
fi

mkdir -p storage/uploads storage/jobs storage/results
touch storage/uploads/.gitkeep storage/jobs/.gitkeep storage/results/.gitkeep

# --- PM2 ---
echo "==> Starting with PM2 (${APP_NAME})..."
pm2 delete "${APP_NAME}" >/dev/null 2>&1 || true
pm2 start ecosystem.config.js
pm2 save

echo ""
echo "==> Done."
echo "    Health:  http://$(curl -s ifconfig.me 2>/dev/null || echo YOUR_EC2_IP):${APP_PORT}/api/health"
echo "    UI:      http://YOUR_EC2_IP:${APP_PORT}/"
echo "    Logs:    pm2 logs ${APP_NAME}"
echo "    Update:  bash deploy/ec2-update.sh"
echo ""
echo "Remember to put ANTHROPIC_API_KEY (and optional API_KEY) in ${APP_DIR}/.env then:"
echo "    pm2 restart ${APP_NAME}"
