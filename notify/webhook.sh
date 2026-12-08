#!/bin/bash
# Notify adapter: a chat incoming webhook (Slack, Mattermost, Discord, Teams,
# Google Chat, or anything that takes a small JSON POST).
# notify.env:  WEBHOOK_URL=https://...
#              WEBHOOK_FIELD=text        (the JSON key for the message: "text" for
#                                         Slack/Mattermost/Teams/Google Chat, "content" for Discord)
# Posts the subject and the report's opening paragraph; the full report stays
# on the box. The webhook URL is a credential: it lives only in notify.env.
. "$(dirname "$(readlink -f "$0")")/_common.sh"
: "${WEBHOOK_URL:?set WEBHOOK_URL in notify.env}"
payload=$(python3 -c 'import json,sys; print(json.dumps({sys.argv[1]: sys.argv[2] + "\n\n" + sys.argv[3]}))' \
  "${WEBHOOK_FIELD:-text}" "$TITLE" "$(short_body 1500)")
code=$(curl -sS -m 30 -o /dev/null -w '%{http_code}' -H 'Content-Type: application/json' \
  --data-binary "$payload" "$WEBHOOK_URL") || code=000
sent "webhook:$code"; case "$code" in 2??) exit 0;; *) exit 1;; esac
