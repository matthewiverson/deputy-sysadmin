---
name: deputy-sysadmin-install
description: Install and tailor deputy-sysadmin on this server — a daily AI maintainer with harness-enforced fences, an independent reviewer that writes the report, approvals by token at the box, and optional add-ons (phone approvals through an MCP relay, a reboot window). Use when the operator asks to set up deputy-sysadmin, the maintainer, the reviewer, or agent approvals on a box.
---

# Installing deputy-sysadmin on this server

You are a Claude Code session on the target server, working with the operator.
The kit is a git checkout (ask where, or `git clone` it). Nothing here is done
without the operator's go-ahead: every step below that changes the system is
proposed first, then run.

Install **core first** and get one clean watched run before any add-on. Core
needs only the box and Claude Code.

## 0. Read first
`README.md`, `docs/PLAN-TEMPLATE.md`, `docs/DESIGN-NOTES.md`,
`hooks/fence.json.example`, `notify/README.md`. Know the three tiers before
asking about them.

## 1. Discover the box (read-only)
- Who is the operator user (has sudo)? Is there an existing dated change log
  and a credentials registry? If not, propose creating a change log (e.g.
  `~/docs/CHANGELOG.md`) — the maintainer appends to it.
- How should reports reach the operator? If they have a script that already
  reaches them, use it. Otherwise choose a `notify/` adapter with them:
  start with `file.sh` (nothing leaves the box) and move to push, chat or
  email once the first run is clean.
- Which services matter (to probe after restarts)? Which venvs hold the
  box's own code? Which vendor .deb, if any, is routinely updated by hand?
- Where do the operator's documents / data live? Those paths go in the
  never-list. Check their permissions now: the reviewer will be an ordinary
  user, held only by file permissions, so anything world-readable (document
  folders, backup archives, a home directory at 755) is readable by it.
  After install, test as the reviewer (`sudo -u reviewer test -r <path>`)
  that it cannot read what `secret_paths` and `never_paths` name; the
  installer does this for literal paths and prints warnings. Close the
  specific folders, not a whole tree: anything a web server serves must
  stay readable. Propose the tightening to the operator; do not widen the reviewer's access to fix a
  check.
- For later: is there an authenticated MCP server the operator already uses
  from the Claude app? Only then is the phone-approvals add-on an option.

## 2. The hiring decision — section 3, with the operator
Walk `docs/PLAN-TEMPLATE.md` §3 with them, in plain language, one list at a
time. Write their answers into `/etc/deputy-sysadmin/scope.md` (as "may"),
`/etc/deputy-sysadmin/fence.json` (the regexes), and the plan. Ask explicitly:
- "What must never happen on this box, even if you approved it by mistake?"
  → 3c / `never_paths`, `never_cmds`, `secret_paths`.
- "What would you want to be asked about first?" → 3b / `propose_*`.
- "What are you happy to let it do and read about afterwards?" → 3a / scope.md.
- "Who reads the daily report, and how should it be written for you?" →
  `OPERATOR_PROFILE` in the conf, in their own words; if they want a different
  structure than the default three tiers, write `/etc/deputy-sysadmin/report-contract.md`.
Default to the template's lists; add, don't remove, unless they say so.

## 3. Reviewer checks
Copy `reviewer/reviewer-checks.example.md` to
`/etc/deputy-sysadmin/reviewer-checks.md` and rewrite it for this box: what logs,
what services, what counts as normal. If the box has no reviewer yet, this
IS the reviewer; if it has one, merge its existing checks in. The output
contract and the agent checks live in the kit's template and are not edited
here.

## 4. Config and install (core)
`deputy-sysadmin.conf` from the example, with `ADDONS=""`. If using a notify
adapter, `notify.env` from `notify/notify.env.example`. Then
`sudo ./install.sh`. It refuses to finish if the fence self-test fails. Read
its "next steps" output; do them in order and propose each.

## 5. Authentication
Ask the operator which `AUTH_MODE` they want: `token` (`claude setup-token`
as each agent user → `~/.config/claude-cron/env`; for the reviewer use the
full path, `sudo -u reviewer -H /home/reviewer/.local/bin/claude setup-token`;
the installer has already created the empty files) or `api` (an API key →
`~/.config/deputy-sysadmin/api.env`). Point them at Anthropic's documentation
and their plan's terms for the choice; don't advise on it. Either way, mode
600, and register the credential in the operator's registry.

## 6. First watched run
Test the notify command by hand. Run the maintainer by hand with the operator
watching, then the reviewer by hand. Read the report together (with `file.sh`
it is the newest file in `REPORT_DIR`). Expect fence false positives: for
each, fix `fence.json`, add the exact command to
`/etc/deputy-sysadmin/fence-tests.tsv`, and re-run `fence-selftest.sh`.

Then prove the approval path: write a harmless proposal by hand with
`steps: ["touch /tmp/marker"]` (format in the maintainer prompt), and have the
operator run `deputy pending`, `deputy show <token>`, `deputy approve <token>`
in their own terminal. Confirm the marker, the ledger line and the result
notification. Do not enable the crons until a watched run is clean.

## 7. Go live (core)
Crons for both users. The doctrine line (plan §8) into the box's instructions
file. A dated change-log entry listing everything installed, and the rule
that every new cron/timer gets a reviewer check in the same change.

## 8. Add-ons, one at a time, after core has run unattended for a few days
Add the name to `ADDONS` in the conf, re-run `sudo ./install.sh` (it
re-renders the prompts so the report and the checks mention the add-on), and
log it.
- **phone-approvals**: set `APPROVERS`. Wire
  `addons/phone-approvals/mcp_example.py` into the MCP server; give its
  service write access to the approvals spool only (on a hardened unit: a
  `ReadWritePaths=` drop-in, then `daemon-reload` + restart). Test with the
  same harmless proposal, approved from the phone.
- **reboot-window**: set `REBOOT_WINDOW` and `BUSY_PROCS` (add the box's
  backup and sync tools). Optionally `apt install needrestart`. Then
  `systemctl enable --now reboot-window.timer`.

## Rules while installing
- Propose, then act. One change per step; a change-log line per change.
- Never run `deputy approve` yourself: approving is the operator's act, in
  their terminal.
- Never put the live config (`/etc/deputy-sysadmin/*`) in a public repository.
- If the operator's existing conventions conflict with the kit's defaults,
  flag it and follow the operator.
