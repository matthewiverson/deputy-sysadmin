# Notify adapters

`NOTIFY_CMD` in the conf is any executable that takes three arguments:

    <info|warning|critical> <subject> <body>

The reviewer's daily report and the runner's result messages both go through
it. If you already have a script that reaches you, point `NOTIFY_CMD` at it and
ignore this folder. Otherwise pick one of these; the installer copies them to
`LIB_DIR/notify/`, so set for example
`NOTIFY_CMD=/usr/local/lib/deputy-sysadmin/notify/ntfy.sh`.

| Adapter | Reaches you by | Carries | Needs |
|---|---|---|---|
| `file.sh` | nothing leaves the box | full report, on disk | nothing |
| `ntfy.sh` | phone push (ntfy app) | subject + opening paragraph | a topic URL |
| `pushover.sh` | phone push (Pushover app) | subject + opening paragraph | app token, user key |
| `webhook.sh` | a chat channel | subject + opening paragraph | an incoming-webhook URL |
| `smtp.sh` | email | full report | `msmtp` and an SMTP account |

Every adapter archives the full report in `REPORT_DIR` (default
`/var/local/agent-reports`) before sending, and appends one line per send to
`REPORT_DIR/send.log`. Push and chat messages are short by nature, so those
adapters send the subject and the report's first paragraph, and say where the
full report is. The default report contract puts the thing that matters most
in that first paragraph.

Settings go in `/etc/deputy-sysadmin/notify.env` (see `notify.env.example`):
operator-owned, mode 600. The fence treats it as a secret, so the maintainer
cannot read a topic name or a webhook URL, and it cannot run the adapter. The
reviewer reaches the adapter only through the fixed-argument `reviewer-alert`
wrapper.

Test one by hand, as the operator user:

    /usr/local/lib/deputy-sysadmin/notify/ntfy.sh info "test" "first line of a test report"

Writing your own: source `_common.sh` for `$TITLE`, `$BODY`, `$REPORT_FILE`,
`short_body <chars>` and `sent <result>`, then send. Exit non-zero on failure.
