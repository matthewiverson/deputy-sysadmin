# Design notes — why it's shaped this way, and what went wrong first

These are the decisions behind deputy-sysadmin and the lessons from running it. The
failures are the useful part.

## Why hooks, not prompts

The first draft had one agent that did the work and reported on it, with a
prompt saying "log everything you do." That depends on prompt adherence. Two
things changed it.

First, Claude Code hooks: scripts the harness runs before and after every
tool call, outside the model's control. A pre-tool hook writes the command
into the system journal before it executes; a post-tool hook writes the
result. The model cannot skip, reorder, or forget it. The journal is
root-owned, so the agent, running as a user with sudo, cannot alter an entry
without a sudo that itself lands in the auth log. The harness also records the
full transcript. Two mechanical records, neither written by the actor.

Second, the same pre-tool hook can refuse. Exit code 2 blocks the command and
feeds the reason to the model. So the "never" list and the "propose" list
became pattern lists in a config file, enforced by the harness regardless of
what the prompt says or how the model reasons. The prompt still shapes the
quality of the work. Safety no longer depends on it.

## Why the reporter has no privilege

Separate doing from reporting, and the reporter is a separate unprivileged
user that only reads and sends the report: in the journal group, no sudo but
a fixed-recipient notify wrapper. The maintainer writes no report. It acts, files proposals when it
wants approval, and appends a terse narrative line to the change log. The
reviewer reads the journal, the proposals, and that narrative, and
cross-checks them: "maintainer's note says it upgraded X; journal shows the
install and the restart; probe returned 200." Or: "note claims X; no matching
command in the ledger." That gap is a finding, and it's the exact failure
the design is meant to catch.

The asymmetry is the point. The privileged agent is logged and fenced by
machinery and does no talking. The unprivileged agent does the talking from a
fixed record. Its accuracy still rests on a model, but it has no power to
change anything, so an error there is embarrassing rather than dangerous.

## "Forbidden can't become a proposal"

The relay is designed so the worst case of the whole automated system is
bounded by the "propose and wait" list: actions the operator would be fine
approving from a chat window after reading a summary. The "never" list is
different: the operator's documents, backups, allowlists, the reviewer, the
fence itself. If a forbidden action could become a proposal, an agent
manipulated by something it read in a log, plus one careless approval, could
reach them. Keeping them out of the proposal path means no sequence of
automated steps and approvals gets there.

The cost showed up immediately: a legitimate, in-scope action (updating the
reviewer's own Claude Code) got classified as forbidden by an over-broad path
rule and had nowhere to go. The right fix was correcting the classification,
not opening a door from forbidden to proposable. The release valve added
later is the SUGGESTION: a note for the operator's next session at the box,
visible in the report and to `deputy pending`, never executable.

## What the fence got wrong (and the shape of each fix)

Every early block was a false positive on a read-only command. The maintainer handled each correctly, reporting instead of
retrying, but a fence that blocks investigation costs you the investigation
you wanted.

1. **First-word-only read detection.** `uptime; tail ledger` was blocked
   because the first word wasn't a read command and the ledger is protected.
   Fix: split the command at real shell operators and judge each segment.
2. **Keyword matches inside quoted strings.** A `journalctl | grep -iE
   'power|poweroff|halt'` during a log investigation was blocked as a
   reboot. Fix: blank quoted strings before applying command-word rules
   (path rules still see the full text).
3. **Redirections hidden by the read list.** Once `echo` counted as read-only,
   `echo x >> ledger` became a read. Fix: any redirection to a real file makes
   the segment a write.
4. **Secrets readable because reads were fine.** `cat ~/.config/.../password`
   is a read. Fix: a secrets list where even reads are forbidden.
5. **Allowances that only matched bare commands.** The allowed reviewer update
   was blocked when written as `... claude update 2>&1 | tail -3`. Fix:
   allowances apply per segment with trailing redirections stripped.
6. **The splitter cut `2>&1` at its `&`.** Fix: keep `>&` and `&>` with their
   redirection.
7. **The pipeline rule went dead after segmenting.** `curl … | sudo bash`
   became two harmless segments. Fix: pipeline rules run on the whole command
   before segmenting. Found by the kit's own test suite, not in production.

More came from a second box reviewing the kit before installing it,
each a variation on "the fence matched text where the shell has grammar":

- pip takes options before its subcommand, so `pip -q install x` was never
  seen as an install. Fix: split the command into words and find the
  subcommand, instead of matching the phrase.
- A blocklist of package sources kept growing (URLs, files, other indexes,
  variables, config). Fix: an allowlist of the one shape an unattended
  install may take; everything else is a proposal.
- `ls $(sudo reboot)` passed, because the first word was read-only and the
  shell runs the inside first. Fix: every substitution body is judged as a
  command of its own.
- `timeout 5 sudo reboot` passed, because the reboot rule was anchored to the
  first word (so that `grep reboot file` would not trip it). Fix: find the
  word in command position by skipping wrappers, the same way pip is found.
- `find ... -delete` counted as read-only because `find` usually is. Fix:
  read-only is a property of the use, not of the first word.

- `A=/srv/data; rm -rf $A/x` passed, and so did `rm -rf ~/Documents` where
  the rule named the full path. Fix: substitute what can be resolved (plain
  assignments, literal loops, the home directory) and judge the result. The
  first version of the companion rule, "refuse any word that begins with an
  unresolved variable", refused sixteen ordinary commands in a replay of a
  month of real use; it was narrowed to variables used as the command, the
  start of a path, or a redirect target.

- `cd /protected && rm -rf x` passed, and so did a bare `rm -rf Documents`
  typed in the home directory: no protected path appears in either. A small
  test settled what the fix could rely on: the working directory persists
  from one command to the next, and the hook input carries the current one.
  Fix: follow the directory from there through each `cd`, and judge
  relative paths where they point. The first version did it by gluing the
  directory onto the command text and treating everything run inside a
  protected directory as a write to it. On a box whose virtualenvs live
  inside a protected tree that refused the daily routine, and rules written
  for one half of the glued string matched across into the other. The
  version that stuck judges each resolved path on its own, and counts the
  directory only when a command names something relative or acts on the
  directory itself.

After five rounds the findings had moved from "a natural command slips
through" to "a contrived one does". That is the point to stop tightening and
write the limit down: the fence guards against an agent that wanders, and the
journal and the unprivileged reviewer are what stand behind it. One habit
came out of it that is worth more than any single rule: before installing a
fence change, replay a few weeks of the maintainer's real commands through
the old and the new fence and read every outcome that changed.

The regression suite exists because of this list. Every fix added the exact
blocked command as a case. No fence edit installs without the suite passing.

## The agent that proposes must not be able to approve

Found while restructuring the kit, after weeks in production: the maintainer
runs as the operator user, and the approvals spool belongs to the operator
user, so nothing stopped the maintainer from writing a request file there and
approving its own proposal. The runner would still have refused anything on
the "never" list, so the bound held, but the "propose and wait" tier was
resting on the prompt. The fence now refuses any write to the spool and any
run of the runner or the `deputy` command, and the command refuses to approve
without a terminal. The lesson: for every gate, ask which user can open it,
and whether the agent is that user.

## A clean scan is not a healthy dependency

On a second box, a service depended on a library whose author had
deprecated it months earlier: the package index carried the Inactive
classifier. Nothing had failed yet, and a weekly vulnerability scan reported
the package clean the whole time. An author quitting never shows up as a
CVE. The same box was a major version behind on another library, which
nothing flagged either. Hence the liveness check: it asks the index whether
each package is still alive and how far behind the box is, by comparing
fields, never by reading prose.

The same review pointed out the opposite risk. An agent that upgrades daily
and unattended will take a release published an hour ago, and reading the
changelog first is no defence when the attacker wrote it. The scope now has a
waiting period, and because a rule in a prompt is the weak form, the fence
enforces it through pip's own upload-date cutoff.

## State the runner acts on must be the runner's

The fix for reboots (a proposal marked REBOOTING, closed on the next boot)
reopened the self-approval hole within a day: the marker lived in the
proposal file, which the maintainer writes, so a file that merely claimed to
be mid-reboot got its check commands run, unfenced, and ledgered as an
executed approval. The reviewing box caught it. The rule it restates: a
proposal file is a request, written by the party asking. Anything the runner
will act on without a fresh approval (that it was approved, by whom, what to
run next) belongs in a place only the runner writes, and checks get the same
forbidden-step judgement as steps.

## Core and add-ons

The first deployment had an MCP server and a mail API already, so the kit
assumed both. Neither is essential. The loop that matters is maintainer,
record, fence, reviewer, report, approval; the approval only has to come from
the operator, and a terminal on the box is the simplest place that is true.
So the runner takes approvals from a terminal in core, and the phone relay
became an add-on that feeds the same runner. Notification got the same
treatment: a three-argument command, with small adapters for the usual
channels and one that sends nothing at all.

## Notification and approval are separate channels

On the first deployment, email from the box's own alert path was the channel
that reliably reached a phone. Pushing to the Claude app from the box did not
prove reliable in our testing at the time of writing. So that box uses email
to notify and the Claude app, via the MCP relay, to approve. The app can't be woken by the box;
it's a place the operator goes when the email tells them to.

## Approval channels considered and rejected

- **A persistent Claude session as a relay.** Same function as the MCP tool,
  worse body: depends on the push that failed, needs a login that expires,
  and is a full privileged process trimmed by instructions rather than
  something that cannot do more by construction.
- **Chat platforms.** Not every operator has one in daily use, and a bot in
  a shared channel acts for whoever is in the channel, so the relay would lose
  the per-user identity that is the whole point of the approval channel.
- **A hub showing proposals from several servers.** Rejected: it widens the
  trust boundary. Each server keeps its own relay under its own connector,
  and servers never talk to each other.

## Scope as "may", not "must"

Design choice: the maintainer decides whether to run a full package upgrade
today or defer it, and the scope reads as permission, not command. Daily runs with judgment turned out better than a
weekly schedule: on quiet days the maintainer reads the reviewer's findings,
does nothing, and says why. Deferring is a legitimate outcome.

## The reboot window and the gap it had

The first version rebooted only when the kernel's reboot-required flag was
set. Library-only updates (systemd, libnss, and the like) never set it, so a
box could run for weeks with core daemons on stale libraries and the window
reporting "nothing pending" every time. The maintainer noticed its own
wrong note about it and filed a suggestion; the fix was to make the window
also fire when `needrestart` lists services on replaced libraries. The
lesson is the general one: a condition written as "the flag exists" quietly
excludes every case that doesn't set the flag.

## When the textbook fix needs more privilege

Once, the obvious fix for a contention problem required widening a documented
read-only boundary between two components. That is a doctrine decision, not a
tuning one, so it went to the operator as a proposal and a less elegant fix
was used instead. The lesson generalizes: when the clean solution needs more
privilege than the design grants, that's a decision for the operator, and it
belongs in the plan, not in a quiet change.
