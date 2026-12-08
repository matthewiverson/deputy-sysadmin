#!/bin/bash
# Reboot window (add-on; plan §7). Fired by reboot-window.timer. Reboots ONLY if
# (a kernel is pending OR services run on replaced libraries) AND nobody is
# logged in AND no backup/sync/agent work is running. Deterministic script, no agent. Journals
# its decision either way (tag reboot-window) so the reviewer can confirm it.
set -u
. /etc/deputy-sysadmin/deputy-sysadmin.conf
BUSY_PROCS=${BUSY_PROCS:-'rsync|borg|apt-get|dpkg|agent-runner|claude '}
log(){ echo "$*" | systemd-cat -t reboot-window; }
# Two reasons to reboot: a pending kernel (/var/run/reboot-required), OR services
# still running on libraries apt has since replaced (needrestart lists them;
# library updates never set the kernel flag, so without this the window would
# never fire for them). needrestart is optional: without it, kernel-only.
pkgs=""
if [ -f /var/run/reboot-required ]; then pkgs="kernel: $(tr '\n' ' ' < /var/run/reboot-required.pkgs 2>/dev/null)"; fi
if command -v needrestart >/dev/null; then
  nr=$(needrestart -b 2>/dev/null)
  stale=$(printf '%s\n' "$nr" | awk -F': ' '/^NEEDRESTART-SVC:/{print $2}' | tr '\n' ' ')
  ksta=$(printf '%s\n' "$nr" | awk -F': ' '/^NEEDRESTART-KSTA:/{print $2}')
  [ -n "$stale" ] && pkgs="${pkgs}stale-lib services: $stale"
  # KSTA: 0 unknown, 1 current, 2 ABI-compatible upgrade pending, 3 version upgrade pending
  case "$ksta" in 2|3) pkgs="${pkgs} kernel-status:$ksta";; esac
fi
if [ -z "$pkgs" ]; then log "no reboot pending (no kernel flag, no services on stale libraries); nothing to do"; exit 0; fi
# Who is logged in: ask logind. `who` reads utmp, which recent systemd releases
# no longer write, so it reports nobody even with a session open. `who` stays
# as the fallback for boxes without logind.
if command -v loginctl >/dev/null; then
  sessions=$(loginctl list-sessions --no-legend 2>/dev/null | awk '{print $1}' | while read -r s; do
    [ "$(loginctl show-session "$s" -p Class --value 2>/dev/null)" = user ] && loginctl show-session "$s" -p Name --value
  done | sort -u | tr '\n' ' ')
else
  sessions=$(who 2>/dev/null | awk '{print $1}' | sort -u | tr '\n' ' ')
fi
if [ -n "$sessions" ]; then log "SKIPPED: reboot pending ($pkgs) but a user is logged in: $sessions"; exit 0; fi
busy=$(pgrep -fa "$BUSY_PROCS" | grep -v pgrep || true)
if [ -n "$busy" ]; then log "SKIPPED: reboot pending ($pkgs) but work in progress: $(echo "$busy" | cut -c1-80 | tr '\n' ';')"; exit 0; fi
log "REBOOTING: pending ($pkgs), no sessions, no work in progress"
exec /usr/sbin/shutdown -r +1 "Reboot window: $pkgs"
