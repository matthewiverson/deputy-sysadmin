# deputy-sysadmin

A small framework for letting an AI agent maintain a Linux server unattended,
with the parts that keep it honest done by machinery rather than by prompt
wording. Built on [Claude Code](https://claude.com/claude-code) and run in
production. Extracted from real deployments. Shared as-is; issues welcome.

**Status:** in daily unattended use since October 2026. Built and tested on
Ubuntu with systemd, against Claude Code 2.1.

## The idea in one paragraph

Three roles that are never the same process. A **maintainer** runs daily with
real privilege and a written scope. A **recorder** (Claude Code hooks, run by
the harness, not the model) journals every tool call before and after it runs
and **fences** anything outside the scope — forbidden actions are refused,
approval-worthy ones are turned into proposal files. A **reviewer**, an
unprivileged user, writes the daily report *from that record*, cross-checking
the maintainer's own notes against the journal, and sends it to the operator
in plain language. The operator approves a proposal by its token; a runner
re-checks the proposal's preconditions and executes only its recorded steps.

The operator reads one report a day and approves when asked. Everything else
is on the record.

## Core and add-ons

**Core** is the whole loop and needs nothing but the box and Claude Code: no
inbound service, no MCP server, no mail setup.

| Part | What it is | Where it goes |
|---|---|---|
| `hooks/` | the recorder and the fence (PreToolUse/PostToolUse hooks), the fence's regression suite | `LIB_DIR/maintainer/` (root-owned) |
| `prompts/` | the maintainer's cron wrapper and prompt template, an example scope | rendered into `LIB_DIR/maintainer/` |
| `reviewer/` | the reviewer's wrapper and prompt template, the default report contract, the fixed-argument alert wrapper and its one-line sudoers | `LIB_DIR/reviewer/`, `/usr/local/bin/reviewer-alert` |
| `runner/` | the runner, and `deputy`, the operator's command for approving at the box | `LIB_DIR/agent-runner.py`, `/usr/local/bin/deputy` |
| `notify/` | adapters for getting the report to you: file only, ntfy, Pushover, chat webhook, SMTP | `LIB_DIR/notify/` |
| `docs/` | the plan template (your scope decisions live here) and design notes | your box's docs |
| `skill/` | a Claude Code skill that walks a session on the new box through install | the operator's `~/.claude/skills/` |
| `tools/` | the template renderer the installer uses, the installer's readability check, and `pkg-health.py` | `LIB_DIR/pkg-health.py`; the others run from the checkout |

**Add-ons** are independent of each other. List the ones you want in `ADDONS`
in the conf and re-run the installer.

| Add-on | What it adds | What it needs |
|---|---|---|
| `phone-approvals` | approve by token from the Claude app: a relay module with four functions, the approvals spool, a path unit that fires the runner | an authenticated MCP server you already run and talk to from the app |
| `reboot-window` | a deterministic reboot-if-safe script and timer: fires for a pending kernel, or (with `needrestart` installed) for services running on replaced libraries, and only when nobody is logged in and no backup or agent work is running | nothing; without it every reboot is a proposal |

The prompts are rendered for what you installed: a core-only box's report
tells you to run `deputy approve <token>`; with `phone-approvals` it gives
you the token to say in the app.

## Scope tiers — the hiring decision

The plan template's section 3 has three lists. **Do and record** (unattended,
journaled). **Propose and wait** (a proposal file; the operator approves by
token). **Never** (refused outright, and the runner refuses it too, so no
sequence of automated steps and approvals reaches it). These lists are the
configuration of the fence: `hooks/fence.json.example` shows how they become
regexes. Editing them is editing enforcement. Log it.

A **suggestion** is a fourth outcome: something the maintainer wants but can
neither do nor propose. It writes a note the operator sees in the report and
in `deputy pending`, for the next time they sit down at the box. A forbidden
refusal can become a suggestion. It can never become a proposal.

## Install (short version — the skill has the long one)

```
sudo mkdir -p /etc/deputy-sysadmin
sudo cp deputy-sysadmin.conf.example /etc/deputy-sysadmin/deputy-sysadmin.conf   # edit; ADDONS="" is core only
sudo cp hooks/fence.json.example /etc/deputy-sysadmin/fence.json        # edit: your paths, your never-list
sudo cp prompts/scope.example.md /etc/deputy-sysadmin/scope.md          # edit: what the maintainer MAY do
sudo cp reviewer/reviewer-checks.example.md /etc/deputy-sysadmin/reviewer-checks.md   # edit: your box's checks
sudo ./install.sh
cp /usr/local/lib/deputy-sysadmin/PLAN-TEMPLATE.md ~/docs/MAINTAINER-PLAN.md   # the installer's rendered copy; fill in: your box's doctrine (PLAN_PATH in the conf)
```

Placeholders: `{{KEY}}` in prompt templates and `@KEY@` in unit files are
filled from `deputy-sysadmin.conf` by the installer; the UPPERCASE words in
`fence.json` and `reviewer-checks.md` are for you to edit by hand (any
`{{KEY}}` left in your `scope.md` or `reviewer-checks.md` is filled too).

`install.sh` creates the reviewer user, gives it Claude Code (the operator's
own build installs itself for that user, same version), creates the empty
credential files, renders the prompts, installs everything root-owned, runs the fence self-test, and prints the remaining
by-hand steps: headless logins, a notify test, a first *watched* run, the two
cron lines, and the doctrine line for your box's instructions. It schedules
nothing itself.

A sensible order for a new box: core with `NOTIFY_CMD` set to the `file.sh`
adapter, one watched run, then a real notify channel, then the crons, then
add-ons.

### The report is yours to shape
`OPERATOR_PROFILE` in the conf is one line, in the operator's own words,
about who reads the daily report and how to write for them. The reviewer gets
it verbatim. For a different report structure altogether, put your own
`report-contract.md` in `/etc/deputy-sysadmin/`; the kit's default
(`reviewer/report-contract.default.md`) is a three-tier plain-language shape:
needs your approval, done today, suggestions.

### Authentication and billing
Both agents run Claude Code headless (`claude -p`), once a day each. `AUTH_MODE`
in the conf picks how they log in:

- **`token`** (default): a long-lived subscription login from
  `claude setup-token`, run as each agent user (for the reviewer, by full
  path: `sudo -u reviewer -H /home/reviewer/.local/bin/claude setup-token`,
  since sudo's PATH does not include `~/.local/bin`) and stored in
  `~/.config/claude-cron/env` as `export CLAUDE_CODE_OAUTH_TOKEN=...` (mode
  600). Runs draw on the subscription's allowance; when a limit is hit the run
  fails and waits for the next schedule.
- **`api`**: an Anthropic API key in `~/.config/deputy-sysadmin/api.env` as
  `export ANTHROPIC_API_KEY=...` (mode 600), billed per token.

Which one applies to your plan is between you and your plan's terms; see
Anthropic's documentation on Claude Code authentication and on your
subscription. The kit supports both.

The wrappers unset whichever credential the mode doesn't use, because in
headless mode an API key always wins if both are present. Don't add `--bare`
to the wrappers when using `token`: that flag never reads subscription
credentials. The fence treats both credential files as secrets: the
maintainer cannot read them.

### Notify
`NOTIFY_CMD` is any executable taking `<info|warning|critical> <subject> <body>`:
your own script, or one of the adapters in `notify/` (its README compares
them). Every adapter archives the full report on the box first. Push and chat
adapters then send the subject and the report's opening paragraph; email
carries the whole thing; `file.sh` sends nothing. The reviewer can only reach
`NOTIFY_CMD` through a wrapper that drops every argument but those three, so
nothing it reads in a log can redirect the report, and the adapter's settings
(`notify.env`) are unreadable to the maintainer.

### Approving
At the box, as the operator, in a terminal:

```
deputy pending            # what is waiting; suggestions on file
deputy show 7f2a          # the exact steps, preconditions, rollback
deputy approve 7f2a       # re-check preconditions, run, probe, roll back on failure
deputy decline 7f2a not this week
deputy ack "the test lines in last night's journal were mine"
```

`deputy ack` is for findings rather than proposals: it tells the reviewer you
have seen something, so it moves to an "Acknowledged by you" line instead of
leading the next report. Without it, a finding the reviewer raised yesterday
is marked "also reported yesterday" and placed below anything new.

The runner refuses any step the fence calls forbidden, and records the
approval, the outcome and the approver in the ledger. The maintainer cannot
approve its own proposals: the fence refuses the command and any write to the
approvals spool, and the command itself requires a terminal.

With the `phone-approvals` add-on the same thing happens from the Claude app.
The relay is a Python module with four functions: `pending`, `approve`,
`decline`, `run_agent`. Expose them as tools on the authenticated MCP server
your operator already uses (`addons/phone-approvals/mcp_example.py`). The
server process needs write access to the approvals spool and nothing else
new. Identity is the server's job; the relay checks the verified caller
against `APPROVERS`. A compromised front end gains one power: approving plans
that already exist and that the fence already allows.

## Operating it

- Read the report. "all routine" means the maintainer did routine things and
  the reviewer confirmed them against the record.
- Approve by token. Nothing accepts a bare "yes", on purpose.
- Testing the runner or the fence against a scratch conf (`DEPUTY_CONF=...`)
  journals under `agent-runner-test` and `fence-selftest`, not the tags the
  reviewer audits.
- An approved reboot is finished on the next boot. Before the step, the
  runner records the token and the checks as approved in its own state file
  beside the ledger, which the maintainer may not write. Once the box has
  settled after restarting, the next run of the runner (`deputy pending`,
  or the maintainer's next run) runs those recorded checks and closes the
  proposal. A status written into a proposal file is never trusted: agents
  write those files.
- Every fence block shows up in the report as a finding. Most early ones are
  false positives. Fix the rule, add the command to
  `/etc/deputy-sysadmin/fence-tests.tsv`, re-run `fence-selftest.sh`. That file is
  the memory of what the fence got wrong on your box.
- Before doing maintenance by hand, read the ledger and today's
  `[maintainer]` lines in your change log so you don't undo its work.
- The maintainer may fetch web pages (release notes, changelogs). Fetches are
  journaled like every other tool call but not fenced: the fence governs
  what runs and what is written on the box, not what is read from the web.

## Python packages

Two rules beyond "upgrade what's outdated", both done by machinery:

- **A waiting period on new releases.** `RELEASE_MIN_AGE_DAYS` (default 7).
  Most hijacked releases are pulled within days; a longer wait mostly delays
  legitimate fixes.
  The fence allows one shape of unattended install: `pip install [-U]
  --uploaded-prior-to P<n>D name [name==version ...]`, using pip's own
  cutoff. A requirements file, a URL or path, another index, a `PIP_`
  variable, a pip config change, or a second cutoff is a proposal, and so is
  a younger release that fixes a flagged vulnerability. Needs pip 26.1 or
  newer in each venv (a fresh `python3 -m venv` on an older distribution
  ships an older pip; upgrading it is the first proposal). Around that one
  shape: `pip download` is allowed (it installs nothing); `pip uninstall`,
  `ensurepip`, `pipx`, `uv`, and other languages' installers (`npm`, `gem`,
  `cargo install`, `go install`) are proposals.
- **A liveness check.** About weekly, `pkg-health.py` compares fields from
  the package index for every package in the configured venvs and writes
  what it finds where the maintainer cannot edit it: packages their author
  marked inactive, yanked versions, archived repositories, packages a major
  version behind. It reads directory names in the venv and runs nothing from
  it. The repository check is rate-limited, so it covers a batch each week
  and says how many. The maintainer files a suggestion for each abandoned
  package; the reviewer reports the rest. A clean vulnerability scan says
  nothing about any of these.

## Limits

- Language packages: Python venvs only. A Node, Ruby or Go project on the box
  gets no upgrades, no waiting period and no liveness check from this kit;
  the fence turns their installers into proposals rather than judging them.
- The waiting period covers pip only. `claude update` and a hand-installed
  vendor .deb take whatever is current, and apt relies on the distribution's
  own vetting. A compromise that goes unnoticed for longer than the waiting
  period passes through.
- Debian/Ubuntu with systemd and apt. Nothing here has been tried elsewhere.
- What this protects against, plainly. The maintainer runs as a user with
  sudo, so nothing here can contain a maintainer that is deliberately
  trying to do harm: that would take an operating-system sandbox, which
  this is not. The kit is built for the likelier failures: an agent that
  misjudges, improvises, or is talked into something by text it read in a
  log. For those, the fence stops the plain form of the action, the journal
  records every command whether or not the fence caught it, and a separate
  unprivileged agent reads that record and reports to you. A determined
  escape is not prevented; it is made visible.
- Package hooks are not judged. An allowed command can run things of its
  own: apt's needrestart hook restarts services, a package's install script
  does what it likes. The kit's apt form puts needrestart in list mode so
  restarts stay the maintainer's (or the operator's) decision; other hooks
  run as part of the command that triggered them.
- The fence binds the maintainer only. The reviewer is held by ordinary file
  permissions and nothing else: it has no sudo beyond the alert wrapper, but
  it can read whatever "other" can read. On a box where document folders or
  backup archives are world-readable, the new reviewer user can read them.
  The installer tests the literal paths in your `fence.json` as the reviewer
  and warns; tighten what it finds. Close the specific folders rather than
  a whole tree: a folder a web server serves from has to stay readable.
- The fence reads commands as text. It is a strong guard against an agent
  that wanders, not a sandbox against one determined to escape. Commands
  inside a command are judged as commands: `$(...)`, backticks, `<(...)`,
  and the string given to `sh -c` or `eval`. Read-only is decided by what a
  command does, not only its first word (`find -delete`, `sort -o`, `sed`
  with a write, `awk` that runs commands are not read-only). Shell
  variables are resolved where they can be: one given a plain value earlier
  in the same command, a `for x in a b c` list, `$HOME` and a leading `~`
  are substituted before judging, so `A=/srv/data; rm -rf $A/x` is judged
  as `rm -rf /srv/data/x`. A variable that cannot be resolved and stands
  for the command, the start of a path or a redirect target is refused as
  "not judgeable as written"; one passed as a plain argument (a glob loop's
  `$f`) is not judged. The working directory is followed too: it starts
  where the session is (it persists between commands, and the hook is told
  it), moves with `cd`, and relative paths are judged where they point, so
  `cd /protected && rm -rf x` and `rm -rf Documents` from the home
  directory are judged as writes to those places. The directory matters
  only for what a command names relatively or acts on without naming
  (a glob, `.`, `git pull`, `tar x`, `make`): `systemctl restart`, an
  absolute-path `pip`, or `venv/bin/pip` where the venv is allowed, run
  the same from anywhere. After a `cd` the fence cannot follow (`cd -`,
  `cd $(...)`), relative work is refused as not judgeable. An interpreter
  given code on its command line is judged by that text only, so
  `cd /app && python -c 'open("wsgi.py","w")'` passes: code is not read
  for the files it opens. The same goes for a command run from inside a
  sed script (`sed 's/x/cmd/e'`). Other indirection is not analysed: a command piped
  into an interpreter, or written to a script and run, is judged by the
  text it shows, not by what it becomes. The journal, which records every
  command as run, and the unprivileged reviewer are the backstop there.

## Design notes and lessons

See `docs/DESIGN-NOTES.md`: why hooks and not prompts, why the reporter has no
privilege, what the fence got wrong at first (and the shape of each fix), and
the approval-channel options that were rejected and why.

## License
MIT.
