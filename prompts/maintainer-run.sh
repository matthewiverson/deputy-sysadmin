#!/bin/bash
# deputy-sysadmin maintainer — cron wrapper, runs as the OPERATOR user (default 06:00,
# before the reviewer). Root-owned so the maintainer cannot edit its own prompt,
# fence, or recorder. Config: /etc/deputy-sysadmin/deputy-sysadmin.conf.
set -uo pipefail
CONF=${DEPUTY_CONF:-/etc/deputy-sysadmin}
. "$CONF/deputy-sysadmin.conf"
LIB_DIR=${LIB_DIR:-/usr/local/lib/deputy-sysadmin}
MAINT_LOG_DIR=${MAINT_LOG_DIR:-/var/log/deputy-sysadmin}
MAINTAINER_MODEL=${MAINTAINER_MODEL:-opus}
REVIEWER_HOME=${REVIEWER_HOME:-/home/${REVIEWER_USER:-reviewer}}
export PATH="$HOME/.local/bin:/usr/local/bin:/usr/sbin:/usr/bin:/bin"
export AGENT_RUN_ID="$(date +%Y%m%dT%H%M%S)" AGENT_TAG=maintainer DEPUTY_CONF="$CONF"
mkdir -p "$MAINT_LOG_DIR"
LOG="$MAINT_LOG_DIR/run.log"

# Authentication for the headless run — AUTH_MODE in the conf (default: token).
#   token : a long-lived subscription login from `claude setup-token`, stored as
#           `export CLAUDE_CODE_OAUTH_TOKEN=...` in $HOME/.config/claude-cron/env.
#   api   : pay-per-token API billing, `export ANTHROPIC_API_KEY=...` in
#           $HOME/.config/deputy-sysadmin/api.env.
# In headless mode an API key always wins if both are present, so each mode
# unsets the other. See README "Authentication and billing" for the two files.
AUTH_MODE=${AUTH_MODE:-token}
case "$AUTH_MODE" in
  token)
    unset ANTHROPIC_API_KEY
    [ -f "$HOME/.config/claude-cron/env" ] && { . "$HOME/.config/claude-cron/env"; export CLAUDE_CODE_OAUTH_TOKEN; } ;;
  api)
    unset CLAUDE_CODE_OAUTH_TOKEN
    [ -f "$HOME/.config/deputy-sysadmin/api.env" ] && { . "$HOME/.config/deputy-sysadmin/api.env"; export ANTHROPIC_API_KEY; } ;;
  *) echo "AUTH_MODE must be token or api" >&2; exit 1 ;;
esac

# Pre-dump the reviewer's latest output so the maintainer never reads inside the
# reviewer's home (the fence treats that tree as protected).
# Only the LAST run: from the final "daily review start" marker to the end. Two
# reviewer runs close together must not hand the maintainer yesterday's flags.
sudo -n tail -400 "$REVIEWER_HOME/logs/daily-review.log" 2>/dev/null \
  | awk '/^=== .* daily review start ===/{buf=""} {buf=buf $0 "\n"} END{printf "%s", buf}' > "$MAINT_LOG_DIR/reviewer-latest.txt"
[ -s "$MAINT_LOG_DIR/reviewer-latest.txt" ] || echo "(reviewer log unavailable)" > "$MAINT_LOG_DIR/reviewer-latest.txt"
sudo -n apt-get update -qq >/dev/null 2>&1 || true
# Close any approved proposal that ended in a reboot (its checks run on the next boot).
python3 "$LIB_DIR/agent-runner.py" >/dev/null 2>&1 || true
# Package health: a deterministic check, written where the agent cannot edit it.
# Returns at once unless the last result is older than PKG_HEALTH_DAYS.
timeout 600 python3 "$LIB_DIR/pkg-health.py" >/dev/null 2>&1 || true

if [ -t 1 ]; then TRIGGER=manual; else TRIGGER=schedule; fi   # a watched run has a terminal; cron does not
echo "[$AGENT_RUN_ID] RUN start model=$MAINTAINER_MODEL trigger=$TRIGGER" | systemd-cat -t maintainer
{
  echo "=== $(date -Is) run $AGENT_RUN_ID start ==="
  cd "$HOME"
  claude -p "$(cat "$LIB_DIR/maintainer/prompt.md")" \
    --settings "$LIB_DIR/maintainer/settings.json" \
    --model "$MAINTAINER_MODEL" \
    --allowedTools "Bash,Read,Edit,Write,Grep,Glob,WebFetch" \
    < /dev/null
  RC=$?
  echo "=== $(date -Is) run $AGENT_RUN_ID exit=$RC ==="
  echo "[$AGENT_RUN_ID] RUN end exit=$RC" | systemd-cat -t maintainer
} >> "$LOG" 2>&1
