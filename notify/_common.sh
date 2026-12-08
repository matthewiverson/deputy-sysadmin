# Shared by the notify adapters. Sourced, not run.
# Contract (same as NOTIFY_CMD): <info|warning|critical> <subject> <body>
# Every adapter first archives the full report on the box, then sends what its
# channel can carry. Settings live in /etc/deputy-sysadmin/notify.env (owned by
# the operator user, mode 600; the fence makes it unreadable to the maintainer).
set -u
CONF=${DEPUTY_CONF:-/etc/deputy-sysadmin}
. "$CONF/deputy-sysadmin.conf"
[ -f "$CONF/notify.env" ] && . "$CONF/notify.env"
LEVEL=${1:?level}; SUBJECT=${2:?subject}; BODY=${3:?body}
HOST_LABEL=${HOST_LABEL:-$(hostname)}
case "$LEVEL" in info) TITLE="[$HOST_LABEL] $SUBJECT";; *) TITLE="[$HOST_LABEL ${LEVEL^^}] $SUBJECT";; esac
REPORT_DIR=${REPORT_DIR:-/var/local/agent-reports}
mkdir -p "$REPORT_DIR"
REPORT_FILE="$REPORT_DIR/$(date +%Y-%m-%dT%H%M%S)-$LEVEL.txt"
printf '%s\n\n%s\n' "$TITLE" "$BODY" > "$REPORT_FILE"
SENDLOG="$REPORT_DIR/send.log"
# The opener: the body's first paragraph, cut to $1 characters. Short channels
# (push, chat) carry this plus where the full report is.
opener() { printf '%s' "$BODY" | awk 'NF==0 && seen {exit} NF {seen=1; print}' | cut -c1-"${1:-600}"; }
short_body() { printf '%s\n\nFull report on the box: %s' "$(opener "${1:-600}")" "$REPORT_FILE"; }
sent() { echo "$(date -Is)|$LEVEL|$1|$SUBJECT" >> "$SENDLOG"; }   # the reviewer confirms its own delivery here
