#!/bin/bash
# deputy-sysadmin installer. Idempotent. Run as root:  sudo ./install.sh
# (An optional argument names another conf dir to read; it is for testing the
# installer. The installed components always read /etc/deputy-sysadmin.)
#
# What gets installed is decided by one line in the conf:
#   ADDONS=""                                  core only (the default)
#   ADDONS="phone-approvals reboot-window"     core plus either or both add-ons
# Re-run after changing it. Removing an add-on from the line stops it being
# installed or mentioned in the prompts; this script disables its units.
#
# Expects, in the conf dir (default /etc/deputy-sysadmin):
#   deputy-sysadmin.conf   (copy deputy-sysadmin.conf.example and edit — required)
#   fence.json             (copy hooks/fence.json.example and edit — required)
#   scope.md               (the maintainer's "may" list — copy prompts/scope.example.md)
#   reviewer-checks.md     (your box's reviewer checks — copy reviewer/reviewer-checks.example.md)
#   notify.env             (optional: settings for a notify/ adapter)
#   report-contract.md     (optional: your own shape for the daily report)
#   fence-tests.tsv        (optional: your box's fence regression cases)
#
# Core: root-owned code and rendered prompts under LIB_DIR, the reviewer user,
# the proposals dir, the ledger, the report archive, the `deputy` command.
# Nothing is scheduled: the script prints the two cron lines for you to add
# after a watched first run. It runs the fence self-test and refuses to finish
# if that fails.
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
CONF_DIR=${1:-/etc/deputy-sysadmin}
[ "$(id -u)" = 0 ] || { echo "run as root"; exit 1; }
for f in deputy-sysadmin.conf fence.json scope.md reviewer-checks.md; do
  [ -f "$CONF_DIR/$f" ] || { echo "missing $CONF_DIR/$f (see the header of this script)"; exit 1; }
done
. "$CONF_DIR/deputy-sysadmin.conf"
: "${OPERATOR_USER:?}" "${OPERATOR_NAME:?}" "${NOTIFY_CMD:?}" "${SETUP_LOG:?}"
LIB_DIR=${LIB_DIR:-/usr/local/lib/deputy-sysadmin}; REVIEWER_USER=${REVIEWER_USER:-reviewer}
REVIEWER_HOME=${REVIEWER_HOME:-/home/$REVIEWER_USER}; PROPOSALS_DIR=${PROPOSALS_DIR:-/var/local/agent-proposals}
APPROVALS_DIR=${APPROVALS_DIR:-/var/local/agent-approvals}; LEDGER=${LEDGER:-/var/local/agent-ledger.log}
REPORT_DIR=${REPORT_DIR:-/var/local/agent-reports}
MAINT_LOG_DIR=${MAINT_LOG_DIR:-/var/log/deputy-sysadmin}; MAINT_TIME=${MAINT_TIME:-06:00}; REVIEW_TIME=${REVIEW_TIME:-06:15}
REBOOT_WINDOW=${REBOOT_WINDOW:-"*-*-* 04:00:00"}
ADDONS=${ADDONS:-}
PHONE=0; REBOOT=0
for a in $ADDONS; do
  case "$a" in
    phone-approvals) PHONE=1 ;;
    reboot-window)   REBOOT=1 ;;
    *) echo "unknown add-on '$a' in ADDONS (known: phone-approvals reboot-window)"; exit 1 ;;
  esac
done
[ "$PHONE" = 0 ] || : "${APPROVERS:?phone-approvals needs APPROVERS in the conf}"
OP_HOME=$(getent passwd "$OPERATOR_USER" | cut -d: -f6)
[ -n "$OP_HOME" ] || { echo "OPERATOR_USER $OPERATOR_USER does not exist"; exit 1; }

echo "== core: users and directories"
id "$REVIEWER_USER" >/dev/null 2>&1 || useradd -m -s /bin/bash -G adm,systemd-journal "$REVIEWER_USER"
usermod -a -G adm,systemd-journal "$REVIEWER_USER" 2>/dev/null || true
install -d -o "$REVIEWER_USER" -g "$REVIEWER_USER" -m 755 "$REVIEWER_HOME/logs"
install -d -o root -g root -m 755 "$LIB_DIR" "$LIB_DIR/maintainer" "$LIB_DIR/reviewer" "$LIB_DIR/notify"
install -d -o "$OPERATOR_USER" -g "$OPERATOR_USER" -m 755 "$PROPOSALS_DIR" "$MAINT_LOG_DIR" "$REPORT_DIR"
[ -f "$LEDGER" ] || install -o "$OPERATOR_USER" -g "$OPERATOR_USER" -m 644 /dev/null "$LEDGER"
# The runner's own state (approved reboots awaiting their checks) sits beside the
# ledger. The runner runs as the operator and usually cannot create files in the
# ledger's directory, so create it here and prove it is writable.
[ -f "$LEDGER.rebooting.json" ] || install -o "$OPERATOR_USER" -g "$OPERATOR_USER" -m 644 /dev/null "$LEDGER.rebooting.json"
[ -f "$LEDGER.acks" ] || install -o "$OPERATOR_USER" -g "$OPERATOR_USER" -m 644 /dev/null "$LEDGER.acks"
for f in "$LEDGER" "$LEDGER.rebooting.json" "$LEDGER.acks"; do
  sudo -u "$OPERATOR_USER" test -w "$f" || { echo "$OPERATOR_USER cannot write $f — the runner needs it"; exit 1; }
done
if [ -f "$CONF_DIR/notify.env" ]; then chown "$OPERATOR_USER" "$CONF_DIR/notify.env"; chmod 600 "$CONF_DIR/notify.env"; fi

echo "== core: Claude Code for the reviewer"
# The reviewer runs its own copy ($REVIEWER_HOME/.local/bin/claude). If it has
# none, let the operator's native build install itself for that user, pinned to
# the same version: no download script, nothing piped to a shell.
RV_CLAUDE="$REVIEWER_HOME/.local/bin/claude"
if [ -x "$RV_CLAUDE" ]; then
  echo "   present: $RV_CLAUDE"
else
  OP_BIN=$(readlink -f "$OP_HOME/.local/bin/claude" 2>/dev/null || true)
  case "$OP_BIN" in
    */.local/share/claude/versions/*)
      VER=$(basename "$OP_BIN"); D=$(mktemp -d)
      cp "$OP_BIN" "$D/claude"; chmod 755 "$D" "$D/claude"
      if sudo -u "$REVIEWER_USER" -H "$D/claude" install "$VER" >/dev/null 2>&1 && [ -x "$RV_CLAUDE" ]; then
        echo "   installed $VER for $REVIEWER_USER from $OPERATOR_USER's copy"
      else
        echo "   WARNING: could not install Claude Code for $REVIEWER_USER; install it by hand before the login step"
      fi
      rm -rf "$D" ;;
    *) echo "   WARNING: $OPERATOR_USER has no native Claude Code build to copy; install Claude Code for $REVIEWER_USER by hand before the login step" ;;
  esac
fi

echo "== core: credential files (empty, mode 600, for you to fill)"
AUTH_MODE=${AUTH_MODE:-token}
for pair in "$OPERATOR_USER:$OP_HOME" "$REVIEWER_USER:$REVIEWER_HOME"; do
  u=${pair%%:*}; h=${pair#*:}
  if [ "$AUTH_MODE" = api ]; then f="$h/.config/deputy-sysadmin/api.env"; line="export ANTHROPIC_API_KEY="
  else f="$h/.config/claude-cron/env"; line="export CLAUDE_CODE_OAUTH_TOKEN="; fi
  if [ ! -e "$f" ]; then
    install -d -o "$u" -g "$u" -m 700 "$(dirname "$f")"
    printf '%s\n' "$line" > "$f"; chown "$u:$u" "$f"; chmod 600 "$f"
    echo "   created $f"
  fi
done

echo "== core: what the reviewer can read"
# The fence binds the maintainer only. The reviewer is held by ordinary file
# permissions, so anything world-readable is readable by it. Test the literal
# paths named in fence.json, and the usual suspects, as that user.
python3 "$HERE/tools/literal-paths.py" "$CONF_DIR/fence.json" "$OP_HOME" "$REVIEWER_HOME" | while IFS=$'\t' read -r kind p; do
  [ -e "$p" ] || continue
  sudo -u "$REVIEWER_USER" test -r "$p" 2>/dev/null || continue
  if [ "$kind" = secret ]; then
    echo "   WARNING: $REVIEWER_USER can read $p (a secret path) — tighten its permissions"
  else
    echo "   note: $REVIEWER_USER can read $p (reads there are allowed for the maintainer; decide whether the reviewer should)"
  fi
done

echo "== core: render prompts"
render() { python3 "$HERE/tools/render.py" "$1" "$2" "$CONF_DIR" "$HERE"; }
render "$HERE/prompts/maintainer-prompt.md" "$LIB_DIR/maintainer/prompt.md"
render "$HERE/reviewer/reviewer-prompt.md" "$LIB_DIR/reviewer/prompt.md"
render "$HERE/docs/PLAN-TEMPLATE.md" "$LIB_DIR/PLAN-TEMPLATE.md"   # your values filled in; you copy it and write section 3
render "$HERE/reviewer/sudoers-reviewer" /etc/sudoers.d/92-reviewer.new
chmod 440 /etc/sudoers.d/92-reviewer.new
visudo -cf /etc/sudoers.d/92-reviewer.new >/dev/null || { rm -f /etc/sudoers.d/92-reviewer.new; echo "rendered sudoers file is invalid"; exit 1; }
mv /etc/sudoers.d/92-reviewer.new /etc/sudoers.d/92-reviewer

echo "== core: code (root-owned)"
install -o root -g root -m 755 "$HERE/hooks/fence.py" "$HERE/hooks/record.py" "$HERE/hooks/fence-selftest.sh" "$LIB_DIR/maintainer/"
install -o root -g root -m 755 "$HERE/prompts/maintainer-run.sh" "$LIB_DIR/maintainer/run.sh"
sed "s|/usr/local/lib/deputy-sysadmin|$LIB_DIR|g" "$HERE/hooks/settings.json" > "$LIB_DIR/maintainer/settings.json"; chmod 644 "$LIB_DIR/maintainer/settings.json"
install -o root -g root -m 755 "$HERE/reviewer/reviewer-run.sh" "$LIB_DIR/reviewer/run.sh"
install -o root -g root -m 755 "$HERE/reviewer/reviewer-alert" /usr/local/bin/reviewer-alert
install -o root -g root -m 755 "$HERE/runner/agent-runner.py" "$LIB_DIR/agent-runner.py"
install -o root -g root -m 755 "$HERE/runner/deputy" /usr/local/bin/deputy
install -o root -g root -m 755 "$HERE/tools/pkg-health.py" "$LIB_DIR/pkg-health.py"
install -o root -g root -m 755 "$HERE"/notify/*.sh "$LIB_DIR/notify/"
chmod 644 "$LIB_DIR/notify/_common.sh"
[ -x "$NOTIFY_CMD" ] || echo "WARNING: NOTIFY_CMD $NOTIFY_CMD is not executable (adapters are in $LIB_DIR/notify/)"

if [ "$PHONE" = 1 ]; then
  echo "== add-on: phone-approvals (relay module, approvals spool, runner path unit)"
  install -d -o "$OPERATOR_USER" -g "$OPERATOR_USER" -m 2770 "$APPROVALS_DIR"
  install -o root -g root -m 644 "$HERE/addons/phone-approvals/relay.py" "$LIB_DIR/relay.py"
  sed -e "s|@APPROVALS_DIR@|$APPROVALS_DIR|" "$HERE/addons/phone-approvals/agent-runner.path" > /etc/systemd/system/agent-runner.path
  sed -e "s|@OPERATOR_USER@|$OPERATOR_USER|; s|@LIB_DIR@|$LIB_DIR|" "$HERE/addons/phone-approvals/agent-runner.service" > /etc/systemd/system/agent-runner.service
  systemctl daemon-reload; systemctl enable --now agent-runner.path >/dev/null 2>&1
elif [ -f /etc/systemd/system/agent-runner.path ]; then
  echo "== add-on phone-approvals not in ADDONS: disabling its path unit"
  systemctl disable --now agent-runner.path >/dev/null 2>&1 || true
fi

if [ "$REBOOT" = 1 ]; then
  echo "== add-on: reboot-window (timer installed DISABLED; you enable it)"
  install -o root -g root -m 755 "$HERE/addons/reboot-window/reboot-window.sh" "$LIB_DIR/reboot-window.sh"
  sed -e "s|@LIB_DIR@|$LIB_DIR|" "$HERE/addons/reboot-window/reboot-window.service" > /etc/systemd/system/reboot-window.service
  sed -e "s|@REBOOT_WINDOW@|$REBOOT_WINDOW|" "$HERE/addons/reboot-window/reboot-window.timer" > /etc/systemd/system/reboot-window.timer
  systemctl daemon-reload
elif [ -f /etc/systemd/system/reboot-window.timer ]; then
  echo "== add-on reboot-window not in ADDONS: disabling its timer"
  systemctl disable --now reboot-window.timer >/dev/null 2>&1 || true
fi

echo "== skill for the operator's Claude Code sessions"
if [ -d "$OP_HOME/.claude" ]; then
  install -d -o "$OPERATOR_USER" -g "$OPERATOR_USER" "$OP_HOME/.claude/skills/deputy-sysadmin-install"
  install -o "$OPERATOR_USER" -g "$OPERATOR_USER" -m 644 "$HERE/skill/SKILL.md" "$OP_HOME/.claude/skills/deputy-sysadmin-install/SKILL.md"
fi

echo "== fence self-test (as $OPERATOR_USER, the user the maintainer runs as)"
# The fence resolves ~ and $HOME, so it must be tested with the maintainer's own
# home: as root those would be /root, and a case written `rm -rf ~/x` would be
# judged against the wrong directory.
sudo -u "$OPERATOR_USER" -H env FENCE="$LIB_DIR/maintainer/fence.py" DEPUTY_CONF="$CONF_DIR" \
  "$LIB_DIR/maintainer/fence-selftest.sh" > /tmp/deputy-selftest.$$ 2>&1 && ok=1 || ok=0
tail -1 /tmp/deputy-selftest.$$
if [ "$ok" = 0 ]; then
  grep '^FAIL' /tmp/deputy-selftest.$$ || true; rm -f /tmp/deputy-selftest.$$
  echo "FENCE SELF-TEST FAILED — fix fence.json / fence-tests.tsv before scheduling anything"; exit 1
fi
rm -f /tmp/deputy-selftest.$$

n=0; step() { n=$((n+1)); printf '%s. ' "$n"; }
echo; echo "== installed: core${ADDONS:+ + $ADDONS}.  Next steps, by hand and in order:"
step; cat <<EOF
Headless logins for $OPERATOR_USER and $REVIEWER_USER, per AUTH_MODE
   (README, "Authentication and billing"). The credential files exist, empty,
   mode 600; paste the value after the "=".
     token: as $OPERATOR_USER:   claude setup-token        -> $OP_HOME/.config/claude-cron/env
            for $REVIEWER_USER:  sudo -u $REVIEWER_USER -H $REVIEWER_HOME/.local/bin/claude setup-token
                                 -> $REVIEWER_HOME/.config/claude-cron/env
            (full path: sudo's PATH does not include ~/.local/bin)
     api:   an API key in each user's ~/.config/deputy-sysadmin/api.env
EOF
step; cat <<EOF
Prove the notify channel, as $OPERATOR_USER:
     $NOTIFY_CMD info "test" "a test from deputy-sysadmin"
EOF
step; cat <<EOF
First WATCHED run:   sudo -u $OPERATOR_USER $LIB_DIR/maintainer/run.sh
   then                 sudo -u $REVIEWER_USER -H $LIB_DIR/reviewer/run.sh
   Read the report. Add any false positive to $CONF_DIR/fence-tests.tsv, fix
   fence.json, re-run the self-test. Try \`deputy pending\`.
EOF
step; cat <<EOF
Crons, once a watched run is clean (the reviewer line goes in $REVIEWER_USER's crontab):
   $OPERATOR_USER:  ${MAINT_TIME#*:} ${MAINT_TIME%:*} * * * $LIB_DIR/maintainer/run.sh
   $REVIEWER_USER:  ${REVIEW_TIME#*:} ${REVIEW_TIME%:*} * * * $LIB_DIR/reviewer/run.sh
EOF
if [ "$PHONE" = 1 ]; then step; cat <<EOF
Phone approvals: wire the relay into your MCP server
   (addons/phone-approvals/mcp_example.py); give that service write access to
   $APPROVALS_DIR and nothing else new. Test with a harmless proposal.
EOF
fi
if [ "$REBOOT" = 1 ]; then step; cat <<EOF
Reboot window: optionally 'apt install needrestart' (adds the
   stale-library condition; without it the window is kernel-only), then
   systemctl enable --now reboot-window.timer
EOF
fi
step; cat <<EOF
Copy $LIB_DIR/PLAN-TEMPLATE.md (rendered with your values) to
   ${PLAN_PATH:-your docs folder} and fill it in; put its
   section 8 line into your box's instructions; add a dated entry in $SETUP_LOG.
EOF
