#!/usr/bin/env bash
set -euo pipefail

# Deploy CSKit API runtime (code + read-only SQLite DB) into /opt/cskit-api/
# and restart cskit-api.service. Safe and idempotent.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
DEST_ROOT="/opt/cskit-api"
DB_SRC="$SRC_ROOT/data/cs-library.db"
SERVICE_USER="cskit-api"

if [[ ! -f "$DB_SRC" ]]; then
  echo "ERROR: Database not found at $DB_SRC" >&2
  exit 1
fi

if ! id -u "$SERVICE_USER" >/dev/null 2>&1; then
  useradd --system --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin "$SERVICE_USER"
fi

mkdir -p "$DEST_ROOT/app/cslib" "$DEST_ROOT/app/api" "$DEST_ROOT/data"

# Sync Python packages (exclude __pycache__)
rsync -a --delete --exclude '__pycache__' --exclude '*.pyc' "$SRC_ROOT/cslib/" "$DEST_ROOT/app/cslib/"
rsync -a --delete --exclude '__pycache__' --exclude '*.pyc' --exclude 'deploy.sh' "$SRC_ROOT/api/" "$DEST_ROOT/app/api/"

# Atomically stage a clean read-only copy of the SQLite database (checkpointed via sqlite3 .backup)
DB_STAGE="$DEST_ROOT/data/cs-library.db.staging"
rm -f "$DB_STAGE"
python3.12 - "$DB_SRC" "$DB_STAGE" <<'PY'
import sqlite3, sys
src = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)
dst = sqlite3.connect(sys.argv[2])
try:
    src.backup(dst)
    dst.execute("PRAGMA journal_mode=DELETE")
    dst.commit()
finally:
    dst.close()
    src.close()
PY

chown -R root:"$SERVICE_USER" "$DEST_ROOT"
chmod 0750 "$DEST_ROOT" "$DEST_ROOT/app" "$DEST_ROOT/app/cslib" "$DEST_ROOT/app/api" "$DEST_ROOT/data"
find "$DEST_ROOT/app" -type f -exec chmod 0640 {} +
chmod 0440 "$DB_STAGE"
mv -f "$DB_STAGE" "$DEST_ROOT/data/cs-library.db"

if systemctl list-unit-files cskit-api.service >/dev/null 2>&1 && systemctl list-unit-files cskit-api.service | grep -q cskit-api.service; then
  systemctl restart cskit-api.service
  for _ in $(seq 1 20); do
    if curl -fsS http://127.0.0.1:3230/health; then
      echo ""
      exit 0
    fi
    sleep 0.5
  done
  echo "ERROR: cskit-api.service did not become healthy in time" >&2
  systemctl status cskit-api.service --no-pager >&2 || true
  exit 1
fi
