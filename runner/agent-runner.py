#!/usr/bin/env python3
"""agent-runner — executes approved agent proposals. Runs as the operator user.

Two ways in, same code path:

  At the box (core). The operator, in a terminal, through the `deputy` command:
      deputy pending              what is waiting, and suggestions on file
      deputy show <token>         the whole proposal: steps, preconditions, rollback
      deputy approve <token>      run it now
      deputy decline <token> [reason]     decline a proposal or clear a suggestion
      deputy ack "<text>"         tell the reviewer you have seen a finding, so it
                                  stops leading the report (kept beside the ledger)
  These need a terminal on purpose: an agent's shell has none.

  From the phone (the phone-approvals add-on). With no arguments the runner
  drains APPROVALS_DIR, fired by agent-runner.path when the relay (relay.py,
  called from your MCP server's tools) writes a request file. A request file
  carries a TOKEN, never instructions:
      req-approve-<token>.json  {"by": "<who>", "at": "<iso>"}
      req-decline-<token>.json  {"by": ..., "at": ..., "reason": "..."}
      req-run-<agent>.json      {"by": ..., "at": ...}

The token selects a proposal an agent wrote earlier in PROPOSALS_DIR. The runner
re-checks every precondition (box changed -> STALE), refuses steps the fence
calls forbidden, runs the recorded steps verbatim, probes, rolls back on
failure, and records everything: journald (tag agent-runner), the ledger, the
box's change log, and one result notification per approval.
"""
import datetime as dt
import getpass
import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path

CONF_DIR = Path(os.environ.get("DEPUTY_CONF", "/etc/deputy-sysadmin"))


def load_conf():
    conf = {}
    try:
        for line in (CONF_DIR / "deputy-sysadmin.conf").read_text().splitlines():
            line = line.strip()
            line = line.split("#", 1)[0].strip()  # trailing comments are allowed in the conf
            if line and "=" in line:
                k, v = line.split("=", 1)
                conf[k.strip()] = v.strip().strip('"').strip("'")
    except OSError:
        pass
    return conf


C = load_conf()
LIB = Path(C.get("LIB_DIR", "/usr/local/lib/deputy-sysadmin"))
APPROVALS = Path(C.get("APPROVALS_DIR", "/var/local/agent-approvals"))
PROPOSALS = Path(C.get("PROPOSALS_DIR", "/var/local/agent-proposals"))
LEDGER = Path(C.get("LEDGER", "/var/local/agent-ledger.log"))
SETUP_LOG = Path(C["SETUP_LOG"]) if C.get("SETUP_LOG") else None
NOTIFY = C.get("NOTIFY_CMD", "")
AGENTS = {"maintainer": str(LIB / "maintainer" / "run.sh")}
for kv in C.get("EXTRA_AGENTS", "").split(","):  # name=/path/to/run.sh,...
    if "=" in kv:
        n, p = kv.split("=", 1); AGENTS[n.strip()] = p.strip()
STEP_TIMEOUT = int(C.get("STEP_TIMEOUT", "900"))


def now() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


# Journal tag. Only a runner reading the installed conf writes under `agent-runner`,
# the tag the reviewer audits; a run against a scratch conf (a test) is tagged apart,
# so sandbox approvals never read as real ones.
JOURNAL_TAG = os.environ.get("AGENT_RUNNER_TAG") or ("agent-runner" if str(CONF_DIR) == "/etc/deputy-sysadmin" else "agent-runner-test")


def journal(msg: str) -> None:
    subprocess.run(["systemd-cat", "-t", JOURNAL_TAG], input=msg + "\n", text=True, check=False)


def ledger(kind: str, token: str, summary: str) -> None:
    line = f"{now()} | {kind} | {token} | {summary}\n"
    with LEDGER.open("a") as fh:
        fh.write(line)
    os.chmod(LEDGER, 0o644)
    journal(line.strip())


def notify(level: str, subject: str, body: str) -> None:
    if NOTIFY:
        subprocess.run([NOTIFY, level, subject, body], check=False, timeout=60)


def setup_log(line: str) -> None:
    if not SETUP_LOG or not SETUP_LOG.exists():
        return
    today = dt.date.today().isoformat()
    head = f"## {today} — [agent-runner]"
    text = SETUP_LOG.read_text()
    newest_first = C.get("SETUP_LOG_NEWEST_FIRST", "0") == "1"
    if head in text and newest_first:
        text = text.replace(head + "\n", head + "\n" + line + "\n", 1)
    elif head in text:  # oldest-first: the new line goes at the end of today's section
        i = text.index(head) + len(head)
        j = text.find("\n## ", i)
        j = len(text) if j < 0 else j
        text = text[:j].rstrip("\n") + "\n" + line + "\n" + ("\n" + text[j:].lstrip("\n") if j < len(text) else "")
    elif newest_first and "\n## " in text:
        text = text.replace("\n## ", f"\n{head}\n{line}\n\n## ", 1)  # newest-first: above the first heading
    else:
        text = text.rstrip("\n") + f"\n\n{head}\n{line}\n"            # same place the maintainer writes: the end
    SETUP_LOG.write_text(text)


def sh(cmd: str, timeout: int = STEP_TIMEOUT) -> tuple[int, str]:
    try:
        r = subprocess.run(["bash", "-o", "pipefail", "-c", cmd], capture_output=True, text=True, timeout=timeout)
        return r.returncode, (r.stdout + ("\n" + r.stderr if r.stderr else "")).strip()
    except subprocess.TimeoutExpired:
        return 124, f"timeout after {timeout}s"


def load_fence():
    """Reuse the maintainer's NEVER rules: the runner refuses what the fence forbids."""
    spec = importlib.util.spec_from_file_location("fence", str(LIB / "maintainer" / "fence.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def forbidden(step: str, fence) -> str | None:
    """The fence's NEVER judgement for a step: per shell segment, for every command
    nested inside it (substitutions, sh -c), with variables resolved and relative
    paths judged where they point (the fence does that expansion)."""
    for cmd in fence.all_commands(step):
        for seg in fence.split_segments(cmd):
            seg, targets = fence.split_marks(seg)
            targets = [t for t in targets if t != "?"]
            u = fence.unquote(seg)
            ro = fence.read_only(seg, u)
            for pat, why in fence.NEVER_CMDS:
                if re.search(pat, u):
                    return why
            if not ro:
                for pat in fence.NEVER_RUN:
                    if re.search(pat, u):
                        return fence.NEVER_RUN_WHY
            for pat in fence.SECRET_PATHS:
                if re.search(pat, seg) or any(re.search(pat, t) for t in targets):
                    return f"touches a secrets path {pat}"
            if not ro:
                for pat in fence.NEVER_PATHS:
                    if re.search(pat, seg) or any(re.search(pat, t) or re.search(pat, t + "/") for t in targets):
                        return f"touches protected path {pat}"
    return None


def boot_id() -> str:
    try:
        return Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    except OSError:
        return ""


def reboots(step: str, fence) -> bool:
    """Does this step restart or power off the box? The runner dies with it."""
    for cmd in fence.all_commands(step):
        for seg in fence.split_segments(cmd):
            if fence.power_cmd(seg) or re.search(r"systemctl\s+(reboot|poweroff|halt|kexec)\b", fence.unquote(seg)):
                return True
    return False


# Reboot state is the RUNNER's, not the agents'. It lives beside the ledger (a
# path the fence forbids the maintainer to write), never in the proposal file:
# an agent writes proposal files, so a status found there proves nothing.
REBOOT_STATE = Path(str(LEDGER) + ".rebooting.json")
ACKS = Path(str(LEDGER) + ".acks")  # the operator's acknowledgements; same protection as the ledger


def reboot_state() -> dict:
    try:
        return json.loads(REBOOT_STATE.read_text())
    except (OSError, ValueError):
        return {}


def save_reboot_state(state: dict) -> None:
    REBOOT_STATE.write_text(json.dumps(state, indent=1))
    os.chmod(REBOOT_STATE, 0o644)


def settled() -> bool:
    """Has the box finished coming up? Probing in the first minute after boot
    fails services that are merely still starting."""
    try:
        up = float(Path("/proc/uptime").read_text().split()[0])
    except (OSError, ValueError):
        up = 0
    rc, out = sh("systemctl is-system-running", timeout=30)
    return up >= 120 and out.strip().splitlines()[-1:] in (["running"], ["degraded"])


def close_rebooted() -> None:
    """Finish approved proposals whose last step was a reboot. The runner cannot
    outlive a reboot, so before the step it records the token, the boot id and
    the probes AS APPROVED in its own state file. On a later boot, once the box
    has settled, it runs those recorded probes and closes the proposal. Only
    tokens in that state file are acted on."""
    state = reboot_state()
    if not state:
        return
    now_boot = boot_id()
    fence = None
    for token, rec in list(state.items()):
        summary = rec.get("summary", "?")
        p = PROPOSALS / f"{token}.json"
        try:
            prop = json.loads(p.read_text())
        except Exception:
            prop = {"token": token, "summary": summary}
        if rec.get("boot_id") == now_boot:
            try:
                age = (dt.datetime.now().astimezone() - dt.datetime.fromisoformat(rec.get("rebooting_at", ""))).total_seconds()
            except ValueError:
                age = 901
            if age < 900:
                continue  # the reboot may still be on its way (shutdown -r +1)
            prop["status"] = "FAILED"; prop["reason"] = "the reboot step ran but the box did not restart"; save(p, prop)
            del state[token]; save_reboot_state(state)
            ledger("FAILED", token, prop["reason"])
            notify("warning", f"Not done ({token}): the box did not restart", f"Not done: {summary}.\nThe reboot step ran at {rec.get('rebooting_at', '')[11:16]} but the box is still on the same boot.")
            continue
        if not settled():
            continue  # still starting; a later run of the runner closes it
        fence = fence or load_fence()
        log, failed = [], None
        for probe in rec.get("probe", []):
            why = forbidden(probe, fence)
            if why:
                failed = f"{probe} (refused: {why})"; break
            rc, out = sh(probe, timeout=180)
            log.append(f"probe $ {probe}\n[rc={rc}] {out[:400]}")
            if rc != 0:
                failed = probe; break
        del state[token]; save_reboot_state(state)
        if failed is None:
            prop["status"] = "EXECUTED"; prop["executed"] = now(); prop["by"] = rec.get("by", "?"); save(p, prop)
            ledger("EXECUTED", token, f"{summary} (closed after the reboot)")
            setup_log(f"- [agent-runner] {token} EXECUTED (approved by {rec.get('by', '?')}): {summary}; box restarted")
            notify("info", f"Done ({token}): {summary}",
                   f"Done: {summary}.\nThe box restarted and {len(rec.get('probe', []))} checks passed afterwards.\n\nDetails (technical):\n\n" + "\n\n".join(log))
        else:
            prop["status"] = "FAILED"; prop["reason"] = f"after the reboot, a check failed: {failed}"; save(p, prop)
            ledger("FAILED", token, prop["reason"][:200])
            setup_log(f"- [agent-runner] {token} FAILED after reboot (check: {failed}): {summary}")
            notify("warning", f"Check failed after reboot ({token}): {summary}",
                   f"The box restarted, but a check afterwards failed: {failed}.\nA reboot cannot be rolled back; look at the box.\n\nDetails (technical):\n\n" + "\n\n".join(log))


def save(p: Path, prop: dict) -> None:
    p.write_text(json.dumps(prop, indent=1))
    os.chmod(p, 0o644)


def handle_approve(token: str, req: dict) -> None:
    p = PROPOSALS / f"{token}.json"
    who = req.get("by", "?")
    if not p.exists():
        ledger("REFUSED", token, f"no such proposal (approved by {who})"); return
    prop = json.loads(p.read_text())
    summary = prop.get("summary", "?")
    if prop.get("status") != "PENDING":
        ledger("REFUSED", token, f"status is {prop.get('status')} (approved by {who})"); return
    # The agent writes `expires`; the file's own modification time is the clock's
    # word on when it was last validated. Whichever is earlier wins: a typed or
    # generous expiry cannot keep a proposal approvable past 72 h (+1 h slack).
    try:
        stale = dt.datetime.now().timestamp() - p.stat().st_mtime > 73 * 3600
    except OSError:
        stale = False
    if stale and not (prop.get("expires") and prop["expires"] < now()):
        prop["expires"] = dt.datetime.fromtimestamp(p.stat().st_mtime + 72 * 3600).astimezone().isoformat(timespec="seconds")
    if prop.get("expires") and prop["expires"] < now():
        prop["status"] = "EXPIRED"; save(p, prop)
        ledger("REFUSED", token, f"expired {prop['expires']} (approved by {who})")
        notify("warning", f"Approval {token} refused: expired", f"{summary}\nexpired {prop['expires']}; the agent will re-file if still needed.")
        return
    fence = load_fence()
    for step in prop.get("steps", []) + prop.get("rollback", []) + prop.get("probe", []):
        why = forbidden(step, fence)
        if why:
            prop["status"] = "REFUSED"; prop["reason"] = f"step forbidden: {why}"; save(p, prop)
            ledger("REFUSED", token, f"forbidden step ({why}): {step[:120]}")
            notify("critical", f"Approval {token} REFUSED: forbidden step", f"{summary}\n\nstep: {step}\nwhy: {why}\n\nAn agent wrote a proposal containing a never-allowed action. Look at how it got there.")
            return
    steps = prop.get("steps", [])
    if any(reboots(s, fence) for s in steps[:-1]):
        prop["status"] = "REFUSED"; prop["reason"] = "a reboot must be the last step: nothing after it can run"; save(p, prop)
        ledger("REFUSED", token, prop["reason"])
        notify("warning", f"Not run ({token}): reboot is not the last step", f"{summary}\n\nA step that restarts the box must come last. The maintainer will re-file.")
        return
    ledger("APPROVED", token, f"by {who}: {summary}")
    for pc in prop.get("preconditions", []):
        rc, out = sh(pc["check"], timeout=120)
        if rc != 0 or pc.get("expect", "") not in out:
            prop["status"] = "STALE"; prop["reason"] = f"precondition failed: {pc['check']} -> rc={rc} {out[:200]}"; save(p, prop)
            ledger("STALE", token, prop["reason"][:200])
            notify("warning", f"Not run ({token}): box changed since the plan was written",
                   f"Not done: {summary}.\nThe box no longer matches what the plan assumed, so nothing was changed. "
                   "The maintainer will re-evaluate on its next run.\n\n"
                   f"Details (technical):\n\nPrecondition no longer holds:\n  {pc['check']}\n  expected: {pc.get('expect','')}\n  got (rc={rc}): {out[:500]}")
            return
    log, failed = [], None
    for step in prop.get("steps", []):
        journal(f"[{token}] STEP {step}")
        if reboots(step, fence):
            # Two-phase: record in the runner's own state that an APPROVED proposal is
            # about to restart the box, with its probes as approved; then do it.
            try:
                state = reboot_state()
                state[token] = {"boot_id": boot_id(), "rebooting_at": now(), "by": who, "summary": summary, "probe": list(prop.get("probe", []))}
                save_reboot_state(state)
            except OSError as e:
                # No record, no reboot: without it the proposal could never be closed.
                prop["status"] = "FAILED"; prop["reason"] = f"could not record reboot state ({e}); the box was NOT restarted"; save(p, prop)
                ledger("FAILED", token, prop["reason"][:200])
                notify("warning", f"Not done ({token}): could not record reboot state",
                       f"Not done: {summary}.\nThe runner could not write {REBOOT_STATE}, so it did not restart the box. Fix the file's permissions and approve again.")
                return
            prop["status"] = "REBOOTING"; prop["by"] = who; save(p, prop)
            ledger("REBOOTING", token, summary)
            sh(step)
            return
        rc, out = sh(step)
        log.append(f"$ {step}\n[rc={rc}] {out[:800]}")
        if rc != 0:
            failed = step; break
    if failed is None:
        for probe in prop.get("probe", []):
            rc, out = sh(probe, timeout=180)
            log.append(f"probe $ {probe}\n[rc={rc}] {out[:400]}")
            if rc != 0:
                failed = f"probe: {probe}"; break
    if failed is None:
        prop["status"] = "EXECUTED"; prop["executed"] = now(); prop["by"] = who; save(p, prop)
        ledger("EXECUTED", token, summary)
        setup_log(f"- [agent-runner] {token} EXECUTED (approved by {who}): {summary}")
        notify("info", f"Done ({token}): {summary}",
               f"Done: {summary}.\nYou approved {token} at {now()[11:16]}. {len(prop.get('steps', []))} steps ran and "
               f"{len(prop.get('probe', []))} checks passed. Rollback available: {'; '.join(prop.get('rollback', [])) or 'none recorded'}.\n\n"
               "Details (technical):\n\n" + "\n\n".join(log))
        return
    rb_log = []
    for rb in prop.get("rollback", []):
        if rb.lower().startswith("none"):
            rb_log.append(rb); continue
        journal(f"[{token}] ROLLBACK {rb}")
        rc, out = sh(rb)
        rb_log.append(f"$ {rb}\n[rc={rc}] {out[:400]}")
    prop["status"] = "ROLLED-BACK"; prop["reason"] = f"failed at: {failed}"; save(p, prop)
    ledger("ROLLED-BACK", token, f"failed at {failed[:120]}")
    setup_log(f"- [agent-runner] {token} ROLLED-BACK (failed at: {failed}): {summary}")
    notify("warning", f"Rolled back ({token}): {summary}",
           f"Not done: {summary}.\nIt failed at: {failed}. The recorded rollback was run; the box should be as it was before. "
           "The maintainer will re-evaluate on its next run.\n\n"
           "Details (technical):\n\nSteps:\n\n" + "\n\n".join(log) + "\n\nRollback:\n\n" + "\n\n".join(rb_log))


def handle_decline(token: str, req: dict) -> None:
    p = PROPOSALS / f"{token}.json"
    if p.exists():
        prop = json.loads(p.read_text())
        prop["status"] = "DECLINED"; prop["reason"] = req.get("reason", ""); prop["by"] = req.get("by", "?"); save(p, prop)
        ledger("DECLINED", token, f"by {req.get('by','?')}: {req.get('reason','')[:160]}")
    else:
        ledger("REFUSED", token, "decline for unknown proposal")


def handle_run(agent: str, req: dict) -> None:
    path = AGENTS.get(agent)
    if not path:
        ledger("REFUSED", agent, f"unknown agent (requested by {req.get('by','?')})"); return
    ledger("RUN-REQUESTED", agent, f"by {req.get('by','?')}")
    subprocess.Popen([path], start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def drain_spool() -> None:
    close_rebooted()
    if not APPROVALS.is_dir():
        return
    for f in sorted(APPROVALS.glob("req-*.json")):
        try:
            req = json.loads(f.read_text() or "{}")
        except Exception:
            req = {}
        name = f.stem
        try:
            parts = name.split("-", 2)
            kind, arg = parts[1], parts[2]
            if not re.fullmatch(r"[a-z0-9]{1,16}", arg):
                ledger("REFUSED", arg[:16], "bad token/agent name")
            elif kind == "approve":
                handle_approve(arg, req)
            elif kind == "decline":
                handle_decline(arg, req)
            elif kind == "run":
                handle_run(arg, req)
            else:
                ledger("REFUSED", arg, f"unknown request kind {kind}")
        except Exception as e:  # never leave a request file wedging the path unit
            ledger("ERROR", name, repr(e)[:200])
            notify("warning", f"agent-runner error on {name}", repr(e))
        finally:
            try:
                f.unlink()
            except OSError:
                pass


def load_all() -> list[dict]:
    out = []
    for p in sorted(PROPOSALS.glob("*.json")):
        try:
            d = json.loads(p.read_text()); d.setdefault("token", p.stem); out.append(d)
        except Exception:
            out.append({"token": p.stem, "status": "UNREADABLE", "summary": "(bad JSON)"})
    return out


def cli_pending() -> None:
    props = load_all()
    pend = [d for d in props if d.get("status") == "PENDING"]
    sugg = [d for d in props if d.get("status") == "SUGGESTION"]
    if not pend:
        print("Nothing pending approval.")
    for d in pend:
        print(f"[{d['token']}] {d.get('summary', '?')}  (expires {d.get('expires', '?')})")
        print(f"    why:  {d.get('why', '?')}\n    risk: {d.get('risk', '?')}")
        print(f"    deputy show {d['token']}   |   deputy approve {d['token']}   |   deputy decline {d['token']}")
    waiting = reboot_state()
    for token, rec in waiting.items():
        print(f"\n[{token}] approved reboot, waiting for its checks after the restart: {rec.get('summary', '?')}")
    orphans = [d for d in props if d.get("status") == "REBOOTING" and d.get("token") not in waiting]
    for d in orphans:
        print(f"\n[{d['token']}] says REBOOTING but the runner has no record of it (never approved, or its state was lost): "
              f"{d.get('summary', '?')}\n    nothing will run it; `deputy decline {d['token']}` clears it")
    if sugg:
        print(f"\nSuggestions on file ({len(sugg)}; not approvable, `deputy decline <token>` clears one):")
        for d in sugg:
            print(f"[{d['token']}] {d.get('summary', '?')}\n    {d.get('what_a_session_could_do') or d.get('why', '')}")


def cli(argv: list[str]) -> int:
    cmd, args = argv[0], argv[1:]
    close_rebooted()
    if cmd == "pending":
        cli_pending(); return 0
    if cmd == "ack":
        text = " ".join(args).strip().replace("\n", " ")
        if not text:
            print('Usage: deputy ack "<what you are acknowledging, in a few words>"'); return 2
        if not (sys.stdin.isatty() and sys.stdout.isatty()) or os.environ.get("AGENT_RUN_ID"):
            print("Refused: ack needs an interactive terminal."); return 1
        try:
            with ACKS.open("a") as fh:
                fh.write(f"{now()} | {getpass.getuser()} | {text[:300]}\n")
        except OSError as e:
            print(f"Could not write {ACKS}: {e}"); return 1
        print("Noted. The reviewer will list it under \"Acknowledged by you\" instead of leading with it."); return 0
    if cmd in ("show", "approve", "decline") and args and re.fullmatch(r"[a-z0-9]{1,16}", args[0]):
        token = args[0]
        p = PROPOSALS / f"{token}.json"
        if not p.exists():
            print(f"No proposal with token {token}. `deputy pending` lists them."); return 1
        if cmd == "show":
            print(p.read_text()); return 0
        # Approving and declining are for a person at a terminal. An agent's
        # shell has no terminal; the fence refuses this command as well.
        if not (sys.stdin.isatty() and sys.stdout.isatty()) or os.environ.get("AGENT_RUN_ID"):
            print("Refused: approve and decline need an interactive terminal."); return 1
        operator = C.get("OPERATOR_USER", "")
        if operator and getpass.getuser() != operator:
            print(f"Run this as {operator} (the ledger and proposals belong to that user)."); return 1
        req = {"by": f"{getpass.getuser()} (at the box)", "at": now(), "reason": " ".join(args[1:])[:300]}
        (handle_approve if cmd == "approve" else handle_decline)(token, req)
        d = json.loads(p.read_text())
        print(f"[{token}] {d.get('status')}" + (f": {d['reason']}" if d.get("reason") else ""))
        return 0 if d.get("status") in ("EXECUTED", "DECLINED") else 1
    print(__doc__); return 2


if __name__ == "__main__":
    sys.exit(cli(sys.argv[1:]) if len(sys.argv) > 1 else drain_spool())
