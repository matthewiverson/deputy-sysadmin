#!/bin/bash
# Notify adapter: ntfy (ntfy.sh or self-hosted) push to a phone.
# notify.env:  NTFY_URL=https://ntfy.sh/your-long-unguessable-topic
#              NTFY_TOKEN=tk_...            (optional: access token for a protected topic)
# Sends the subject as the title and the report's opening paragraph; the full
# report stays on the box. A topic name is a password on public ntfy servers.
. "$(dirname "$(readlink -f "$0")")/_common.sh"
: "${NTFY_URL:?set NTFY_URL in notify.env}"
case "$LEVEL" in critical) PRI=5;; warning) PRI=4;; *) PRI=3;; esac
code=$(curl -sS -m 30 -o /dev/null -w '%{http_code}' \
  ${NTFY_TOKEN:+-H "Authorization: Bearer $NTFY_TOKEN"} \
  -H "Title: $TITLE" -H "Priority: $PRI" \
  --data-binary "$(short_body 1500)" "$NTFY_URL") || code=000
sent "ntfy:$code"; [ "$code" = 200 ]
