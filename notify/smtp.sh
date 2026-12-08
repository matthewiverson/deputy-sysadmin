#!/bin/bash
# Notify adapter: email through an SMTP account, using msmtp (apt install msmtp).
# notify.env:  MAIL_TO=you@example.com   MAIL_FROM=server@example.com
# The SMTP account itself (host, port, user, password) goes in the operator
# user's ~/.msmtprc (mode 600), as msmtp documents. Email carries the full report.
. "$(dirname "$(readlink -f "$0")")/_common.sh"
: "${MAIL_TO:?set MAIL_TO in notify.env}" "${MAIL_FROM:?set MAIL_FROM in notify.env}"
subj=$(python3 -c 'import sys; from email.header import Header; print(Header(sys.argv[1], "utf-8").encode())' "$TITLE")
printf 'From: %s\nTo: %s\nSubject: %s\nMIME-Version: 1.0\nContent-Type: text/plain; charset=utf-8\n\n%s\n' \
  "$MAIL_FROM" "$MAIL_TO" "$subj" "$BODY" | msmtp -f "$MAIL_FROM" -- "$MAIL_TO"; rc=$?
sent "smtp:$rc"; exit $rc
