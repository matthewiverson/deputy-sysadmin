#!/bin/bash
# Notify adapter: Pushover push to a phone.
# notify.env:  PUSHOVER_TOKEN=<application token>   PUSHOVER_USER=<user or group key>
# Sends the subject as the title and the report's opening paragraph (Pushover
# caps a message at 1024 characters); the full report stays on the box.
. "$(dirname "$(readlink -f "$0")")/_common.sh"
: "${PUSHOVER_TOKEN:?set PUSHOVER_TOKEN in notify.env}" "${PUSHOVER_USER:?set PUSHOVER_USER in notify.env}"
case "$LEVEL" in critical|warning) PRI=1;; *) PRI=0;; esac
code=$(curl -sS -m 30 -o /dev/null -w '%{http_code}' \
  --form-string "token=$PUSHOVER_TOKEN" --form-string "user=$PUSHOVER_USER" \
  --form-string "title=${TITLE:0:250}" --form-string "priority=$PRI" \
  --form-string "message=$(short_body 800)" \
  https://api.pushover.net/1/messages.json) || code=000
sent "pushover:$code"; [ "$code" = 200 ]
