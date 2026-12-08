#!/bin/bash
# deputy-sysadmin daily reviewer — runs as the unprivileged REVIEWER_USER (its own
# crontab, default 06:15). No credentials, no sudo except the fixed-recipient
# notify wrapper (reviewer-alert, via sudoers). Root-owned.
set -uo pipefail
CONF=${DEPUTY_CONF:-/etc/deputy-sysadmin}
. "$CONF/deputy-sysadmin.conf"
LIB_DIR=${LIB_DIR:-/usr/local/lib/deputy-sysadmin}
REVIEWER_MODEL=${REVIEWER_MODEL:-sonnet}
export PATH="$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin"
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
LOG="$HOME/logs/daily-review.log"
mkdir -p "$HOME/logs"
{
  echo "=== $(date -Is) daily review start ==="
  claude -p "$(cat "$LIB_DIR/reviewer/prompt.md")" \
    --model "$REVIEWER_MODEL" \
    --allowedTools "Bash,Read,Grep,Glob" < /dev/null
  RC=$?
  echo "=== $(date -Is) exit=$RC ==="
  if [ "$RC" -ne 0 ]; then
    sudo -n -u "$OPERATOR_USER" /usr/local/bin/reviewer-alert warning \
      "Daily reviewer FAILED to run (exit $RC)" "$(tail -20 "$LOG" 2>/dev/null)" || true
  fi
} >> "$LOG" 2>&1
