#!/usr/bin/env bash
set -euo pipefail

# Deploy the CSKit API (code + read-only SQLite DB) into /opt/cskit-api/ and restart cskit-api.service.
# The new code and database are staged beside the live ones and must answer a real citation before
# anything is swapped. If the restarted service is not healthy, the previous version is put back.
# Usage, from the project folder: bash api/deploy.sh   (run the tests first: python3.12 -m pytest -q)

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
DEST_ROOT="/opt/cskit-api"
DB_SRC="$SRC_ROOT/data/cs-library.db"
SERVICE="cskit-api.service"
SERVICE_USER="cskit-api"
APP="$DEST_ROOT/app"
DB="$DEST_ROOT/data/cs-library.db"

[[ -f "$DB_SRC" ]] || { echo "ERROR: Database not found at $DB_SRC" >&2; exit 1; }
if ! systemctl cat "$SERVICE" >/dev/null 2>&1; then
  echo "ERROR: $SERVICE is not installed. Copy $SCRIPT_DIR/cskit-api.service to /etc/systemd/system/, run systemctl daemon-reload and systemctl enable $SERVICE, then deploy again." >&2
  exit 1
fi
if ! id -u "$SERVICE_USER" >/dev/null 2>&1; then
  useradd --system --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin "$SERVICE_USER"
fi

# 1. Stage. Nothing live changes until the staged copy passes its check.
rm -rf "$APP.new" "$DB.new"
mkdir -p "$APP.new/cslib" "$APP.new/api" "$DEST_ROOT/data"
rsync -a --exclude '__pycache__' --exclude '*.pyc' "$SRC_ROOT/cslib/" "$APP.new/cslib/"
rsync -a --exclude '__pycache__' --exclude '*.pyc' --exclude 'deploy.sh' "$SRC_ROOT/api/" "$APP.new/api/"
python3.12 - "$DB_SRC" "$DB.new" <<'PY'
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
chown -R root:"$SERVICE_USER" "$APP.new" "$DB.new"
find "$APP.new" -type d -exec chmod 0750 {} +
find "$APP.new" -type f -exec chmod 0640 {} +
chmod 0440 "$DB.new"

# 2. Check the staged copy as the service user.
runuser -u "$SERVICE_USER" -- env PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$APP.new" python3.12 - "$DB.new" <<'PY'
import sys
from api.fragments import parse_rich_citation
from api.server import ReadOnlyCSLibrary
lib = ReadOnlyCSLibrary(sys.argv[1])
for ref, word in (("John 3:16", "loved"), ("SH 494:10", "Love")):
    text = lib.resolve_rich(parse_rich_citation(ref)[0])["joined_text"]
    if word not in text:
        sys.exit(f"ERROR: staged copy did not resolve {ref}; nothing was deployed")
PY

# 3. Swap, restart, and put the previous version back if the service does not come up healthy.
healthy() {
  for _ in $(seq 1 20); do
    curl -fsS -m 3 http://127.0.0.1:3230/health && { echo; return 0; }
    sleep 0.5
  done 2>/dev/null
  return 1
}
rm -rf "$APP.prev" "$DB.prev"
if [[ -d "$APP" ]]; then mv "$APP" "$APP.prev"; fi
if [[ -f "$DB" ]]; then mv "$DB" "$DB.prev"; fi
mv "$APP.new" "$APP"
mv "$DB.new" "$DB"
if systemctl restart "$SERVICE" && healthy; then
  rm -rf "$APP.prev" "$DB.prev"
  echo "Deployed."
  exit 0
fi
echo "ERROR: $SERVICE did not become healthy" >&2
systemctl status "$SERVICE" --no-pager >&2 || true
if [[ -d "$APP.prev" && -f "$DB.prev" ]]; then
  rm -rf "$APP" "$DB"
  mv "$APP.prev" "$APP"
  mv "$DB.prev" "$DB"
  systemctl restart "$SERVICE" && healthy && echo "The previous version is back in service." >&2
fi
exit 1
