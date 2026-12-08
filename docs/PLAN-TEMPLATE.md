# Server Maintainer — design plan for {{HOST_LABEL}} (fill in, then adopt)

This document is the doctrine your box's instructions point to. Fill in the
blanks deliberately — section 3 is a hiring decision, not a config file —
then record its adoption in your change log. Edit it later like a
constitution: on purpose, with a dated entry.

## 1. Goal

Replace hands-on maintenance sessions (log in, review findings, approve each
fix one by one) with a daily maintainer that does the routine
work itself, whose every action is recorded by machinery, whose work is
reported by a different agent from that record, and which asks for approval
only for a short named list, by token.

Two channels, one each way (fill in yours):
- **Notify →** (your notify channel: a notify/ adapter or your own script).
- **Approve →** `deputy approve <token>` at the box; and, with the
  phone-approvals add-on, the Claude app → (your MCP server)'s relay tools
  (authenticated as the operator; writes one token file).

## 2. Roles — doing, recording, reporting are three different things

| Role | User | Privilege | Runs |
|---|---|---|---|
| Maintainer | `{{OPERATOR_USER}}` | sudo, **fenced by harness hooks** | daily {{MAINT_TIME}} |
| Recorder | the Claude Code harness (hooks) | writes to journald; cannot be skipped by the model | every tool call |
| Reporter + auditor | `{{REVIEWER_USER}}` | read-only; journal group; one sudo (notify) | daily {{REVIEW_TIME}} |
| Runner | `deputy` at a terminal, as the operator | executes ONE pre-written plan after re-checking its preconditions | on approval |
| Approval relay (add-on) | MCP server → runner | writes ONE token file naming a plan | on demand |
| Reboot window (add-on) | plain shell script (no agent) | reboot if conditions hold | {{REBOOT_WINDOW}} |

The agent with privilege does no talking; its actions are captured by the
harness and the journal, neither of which it controls. The agent that talks
has no privilege and reads only the record. Prompt adherence shapes quality,
not safety.

## 3. Scope — the hiring decision

### 3a. Do and record (no prior approval)
(What may the maintainer do on its own judgment? Write it as "may", not
"must". Starting point: `prompts/scope.example.md`.)
-
-

### 3b. Propose and wait (approval token required)
- A reboot (outside the window, if the reboot-window add-on is installed).
- Anything touching ACLs, sudoers, systemd hardening, service users, or a
  documented security boundary.
- New services, timers, crons, path units; changing a schedule.
- Network, firewall, tunnel, DNS config.
- Credentials: creation, rotation, scope changes.
- The backup repository or backup job (anything beyond reading its log).
- Any action not on the 3a list. **Novel = proposal, never improvisation.**
- (box-specific additions)

### 3c. Never (not even with approval)
- Touch the operator's documents or personal data.
- Send messages as a person; change allowlists.
- Destructive operations on backups. Disable or edit the reviewer or the hooks.
- (box-specific additions)
Human-at-keyboard only. The fence refuses these outright; the runner has no
code path for them. A refusal here may become a SUGGESTION, never a proposal.

**Section 3 is the configuration of the fence** (`/etc/deputy-sysadmin/fence.json`).
Editing these lists IS editing enforcement.

## 4. The maintainer run
Daily {{MAINT_TIME}}, before the reviewer. Headless `claude -p` as
`{{OPERATOR_USER}}`, fresh context each run, model {{MAINTAINER_MODEL}}, with a
dedicated settings file so its hooks never apply to interactive sessions.
Recorder hook: every tool call → journald. Fence hook: 3c → block "forbidden";
3b → block "write a proposal". Every change: rollback artifact → action →
probe → on failure roll back → one terse `[maintainer]` line in the change
log. Pending proposals re-validated each run (box changed → withdrawn).
Output: journal (mechanical), change-log lines (narrative), proposal and
suggestion files (intent). **No report. The maintainer never notifies.**

## 5. The report — written by the reviewer, from the record
Audience: the operator, as described by `OPERATOR_PROFILE` in the conf (the
default assumes a phone reader who knows the box's parts by name). Subject
carries the verdict. Two to four sentences first; then "Needs your approval",
"Done today", "Suggestions for a session on the box", "Something looks
wrong", and "Details (technical)" last. The reviewer cross-checks every
change-log claim against the journal; a gap either way is a finding.

## 6. Proposals and approvals
Proposal = `{{PROPOSALS_DIR}}/<token>.json`: agent, summary, why, risk, exact
steps, preconditions (what the box must still look like), rollback, probe,
expiry (72 h from last validation). Suggestion = same file, status
SUGGESTION, no steps, `what_a_session_could_do`. Approve with `deputy approve
<token>` in a terminal at the box. With the phone-approvals add-on, also by
the relay tools `pending`, `approve(token)`, `decline(token)`,
`run_agent(name)`; the token must be said explicitly. The maintainer can do
neither: the fence refuses the command and the spool. Runner: re-checks preconditions → runs recorded steps → probes →
rolls back on failure → journal + ledger + change log + one notification.

## 7. Reboot window (add-on; delete this section if not installed)
{{REBOOT_WINDOW}}: reboot iff (a kernel is pending OR `needrestart` reports
services on libraries apt has replaced — library-only updates never set the
kernel flag) AND nobody is logged in AND no backup/sync/agent work is running.
Out-of-window reboots = 3b proposal.

## 8. The doctrine line for your box's instructions
> Interactive sessions: system-level changes still get explicit operator
> approval first. Scheduled agents on this box run under this plan: 3a unattended and
> journaled by hooks, 3b only via an approved proposal, 3c never. Their report
> is written by the reviewer from the journal, not by the agent. Before doing
> maintenance by hand, read the agent ledger and today's `[maintainer]`
> change-log lines so you don't redo or undo the maintainer's work.

## 9. Build order (one change each, logged each)
1. Hooks + maintainer prompt + proposals dir. **First run watched.** Reviewer
   check for the maintainer in the same change.
2. A real notify channel. A harmless proposal ("touch a marker file")
   approved with `deputy approve`.
3. Doctrine line. Enable the cron. First unattended run.
4. Add-ons, if wanted, once core has run unattended for a few days: phone
   approvals (same harmless proposal, from the phone); the reboot window.

## 10. Decisions recorded
- (date) Scope accepted as starting point.
- (date) Schedule: daily; reporter = reviewer. Add-ons installed: (none / which).
- (date) Approval expiry 72 h, refreshed by each daily validation.
