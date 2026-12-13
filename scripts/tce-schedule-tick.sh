#!/bin/bash
# The VPS cron heartbeat that owns TCE content-run scheduling.
#
# Cron on this box is UTC and does not reliably honour CRON_TZ, so the launcher
# does not try to fire "at 07:15 Asia/Jerusalem". It ticks every five minutes
# and the API decides, in the schedule's own timezone (ZoneInfo, DST included),
# whether an occurrence is due; occurrence keys live in PostgreSQL, so a repeat
# tick, a concurrent tick, a restart or a missed hour create nothing twice and
# catch up within the schedule's catch-up window. The same tick re-drives runs
# that are waiting for a worker once the desktop worker has checked in, and
# saves scripts whose request ended before their job was written (the line's
# scripts_saved / scripts_waiting / scripts_failed).
#
# Crontab line (install once as ziv):
#   */5 * * * * /home/ziv/scripts/run-watched.sh tce-schedule-tick -- \
#       /home/ziv/team-content-engine/scripts/tce-schedule-tick.sh >/dev/null 2>&1
#
# Reads the private key and workspace from the app's own .env; never prints them.
#
# Several workspaces (5-Oct-2026): TCE_SCHEDULE_WORKSPACES=<uuid>,<uuid> in the same
# .env ticks each in turn, one log line each (prefixed ws=<first 8>). Absent, the
# one workspace is TCE_EDITOR_DEFAULT_WORKSPACE_ID and the log line is unchanged.
set -uo pipefail

APP_DIR="${TCE_APP_DIR:-/home/ziv/team-content-engine}"
ENV_FILE="${TCE_ENV_FILE:-$APP_DIR/.env}"
API="${TCE_API_BASE:-http://127.0.0.1:8200}"
LOG="${TCE_TICK_LOG:-/home/ziv/logs/tce-schedule-tick.log}"
mkdir -p "$(dirname "$LOG")"

env_value() { grep -E "^$1=" "$ENV_FILE" 2>/dev/null | head -1 | cut -d= -f2- | tr -d '"' | tr -d "'"; }
KEY="$(env_value TCE_PRIVATE_ACCESS_KEY)"
WS="$(env_value TCE_EDITOR_DEFAULT_WORKSPACE_ID)"
if [ -z "$KEY" ] || [ -z "$WS" ]; then
  echo "$(date -u +%FT%TZ) tick: missing TCE_PRIVATE_ACCESS_KEY or TCE_EDITOR_DEFAULT_WORKSPACE_ID in $ENV_FILE" >>"$LOG"
  exit 1
fi

# Local disable switch shared with the watchdog: a paused box ticks nothing.
if [ -f /home/ziv/state/tce/disabled ]; then
  echo "$(date -u +%FT%TZ) tick: skipped, /home/ziv/state/tce/disabled present" >>"$LOG"
  exit 0
fi

LIST="$(env_value TCE_SCHEDULE_WORKSPACES | tr -d ' ')"
WORKSPACES="${LIST:-$WS}"
MULTI=""
[ -n "$LIST" ] && MULTI=1

tick_one() {
WS="$1"
BODY="$(mktemp)"
# -w prints 000 itself when the connection fails; no fallback echo, or the code doubles.
CODE="$(curl -s -o "$BODY" -w '%{http_code}' -m 60 -X POST "$API/api/v1/content-runs/schedule/tick" \
  -H "Authorization: Bearer $KEY" -H "X-Workspace-Id: $WS" -H "Content-Type: application/json" 2>/dev/null)"
CODE="${CODE:-000}"
SUMMARY="$(python3 - "$BODY" <<'PY' 2>/dev/null
import json, sys
try:
    d = json.load(open(sys.argv[1]))
except Exception as e:
    print(f"unreadable response: {e}"); raise SystemExit
occ = ", ".join(f"{o.get('schedule')}:{o.get('status')}:{o.get('occurrence_key')}" for o in d.get("occurrences", []))
red = ", ".join(f"{r['run_id'][:8]}@{r['stage']}" for r in d.get("redriven", []))
p = d.get("packets") or {}
saved = ", ".join(r["candidate_id"][:8] for r in p.get("redriven", []))
waiting = ", ".join(f"{r['candidate_id'][:8]}@{r.get('job_status')}" for r in p.get("waiting", []))
failed = ", ".join(f"{r['candidate_id'][:8]}@{r.get('job_status')}" for r in p.get("failed", []))
fault = f" scripts_error=({p['error']})" if p.get("error") else ""
w = d.get("worker", {})
print(f"status={d.get('status')} occurrences=[{occ}] redriven=[{red}] scripts_saved=[{saved}] scripts_waiting=[{waiting}] scripts_failed=[{failed}]{fault} worker_online={w.get('online')} ({w.get('detail')})")
PY
)"
rm -f "$BODY"
PREFIX=""
[ -n "$MULTI" ] && PREFIX="ws=${WS:0:8} "
echo "$(date -u +%FT%TZ) tick: ${PREFIX}http=$CODE $SUMMARY" >>"$LOG"
[ "$CODE" = "200" ]
}

FAILED=0
IFS=',' read -r -a WS_LIST <<<"$WORKSPACES"
for one in "${WS_LIST[@]}"; do
  [ -n "$one" ] || continue
  tick_one "$one" || FAILED=1
done
# The installed five-minute cron also drives the owner's portfolio sampler. Detach
# after scheduling so a busy subscription worker cannot delay the other workspaces.
# The sampler takes a non-blocking process lock and checkpoints each repository.
if [ "${TCE_PORTFOLIO_ENABLED:-$(env_value TCE_PORTFOLIO_ENABLED)}" != "0" ] &&
   [ -x "$APP_DIR/.venv/bin/python" ] && [ -f "$APP_DIR/scripts/portfolio_coverage.py" ]; then
  (
    cd "$APP_DIR" || exit 1
    "$APP_DIR/.venv/bin/python" -u scripts/portfolio_coverage.py
  ) </dev/null >>"${LOG%.log}-portfolio.log" 2>&1 &
fi
# Reuse the existing cron and pause switch. A lock prevents overlap, and the
# study's Israel-week ledger handles missed runs, cooldowns and double starts.
if [ "$(date -u +%M)" = "15" ] &&
   [ "${TCE_HOOK_STUDY_ENABLED:-$(env_value TCE_HOOK_STUDY_ENABLED)}" != "0" ] &&
   [ -x "$APP_DIR/.venv/bin/python" ] && [ -f "$APP_DIR/scripts/tce_weekly_hook_study.py" ]; then
  (
    cd "$APP_DIR" || exit 1
    PYTHONPATH=src flock -n /tmp/tce-hook-study.lock timeout 240 .venv/bin/python -u scripts/tce_weekly_hook_study.py
  ) </dev/null >>"${LOG%.log}-hook-study.log" 2>&1 &
fi

# The existing cron checks once an hour. Each workspace independently
# holds successful research and new scripts for seven days. Never delay the tick.
if [ "$(date -u +%M)" = "00" ] && [ "$(env_value TCE_BUSINESS_TRENDS)" != "0" ] &&
   [ -x "$APP_DIR/.venv/bin/python" ] && [ -f "$APP_DIR/scripts/business_trends_week.py" ]; then
  (
    cd "$APP_DIR" || exit 1
    export PYTHONPATH="$APP_DIR/src"
    exec timeout 25m "$APP_DIR/.venv/bin/python" -u scripts/business_trends_week.py
  ) </dev/null >>"${LOG%.log}-trends.log" 2>&1 &
fi
# Owner pitch review and linked document reconciliation use this same heartbeat.
# A separate process keeps Google I/O out of the API request. The lock and
# hourly checkpoint prevent overlaps and repeats across service restarts.
if [ -x "$APP_DIR/.venv/bin/python" ] && [ -f "$APP_DIR/src/tce/editorial/maintenance.py" ]; then
  (
    cd "$APP_DIR" || exit 1
    STATE="/home/ziv/state/tce"
    mkdir -p "$STATE" || exit 1
    export PATH="/usr/local/bin:$PATH" PYTHONPATH="$APP_DIR/src"
    exec flock -n "$STATE/editorial-maintenance.lock" timeout 260 \
      "$APP_DIR/.venv/bin/python" -u -m tce.editorial.maintenance \
      --workspaces "$WORKSPACES" --state "$STATE"
  ) </dev/null >>"$LOG.editorial" 2>&1 &
fi
exit "$FAILED"
