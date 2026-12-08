"""deputy-sysadmin approval relay — the ONLY thing a remote channel may do is write a
token file. Import this from whatever MCP server (or other authenticated
front end) your operator talks to from their phone, and expose the four
functions as tools. See mcp_example.py.

The relay never interprets anything: `approve(token)` writes
`req-approve-<token>.json` into APPROVALS_DIR and the box-side agent-runner
looks the token up in a proposal an agent wrote earlier. Compromising the
front end gains the attacker exactly one power: approving plans that already
exist and that the fence already allows.

Identity is the caller's job: pass `caller` (an email or username your server has
verified). Only callers listed in APPROVERS may approve, decline or run.
"""
import json
import os
import re
import time
from pathlib import Path

CONF_DIR = Path(os.environ.get("DEPUTY_CONF", "/etc/deputy-sysadmin"))


def _conf():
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


C = _conf()
PROPOSALS_DIR = Path(C.get("PROPOSALS_DIR", "/var/local/agent-proposals"))
APPROVALS_DIR = Path(C.get("APPROVALS_DIR", "/var/local/agent-approvals"))
LEDGER = Path(C.get("LEDGER", "/var/local/agent-ledger.log"))
APPROVERS = {u.strip().lower() for u in C.get("APPROVERS", "").split(",") if u.strip()}
KNOWN_AGENTS = ["maintainer"] + [kv.split("=", 1)[0].strip() for kv in C.get("EXTRA_AGENTS", "").split(",") if "=" in kv]


def _load_proposals() -> list[dict]:
    out = []
    for p in sorted(PROPOSALS_DIR.glob("*.json")):
        try:
            d = json.loads(p.read_text()); d.setdefault("token", p.stem); out.append(d)
        except Exception:
            out.append({"token": p.stem, "status": "UNREADABLE", "summary": "(bad JSON)"})
    return out


def pending() -> str:
    """Three tiers: PENDING proposals (approvable by token), SUGGESTIONS (notes
    for a session at the box; not approvable), and recent history."""
    props = _load_proposals()
    pend = [d for d in props if d.get("status") == "PENDING"]
    sugg = [d for d in props if d.get("status") == "SUGGESTION"]
    other = [d for d in props if d.get("status") not in ("PENDING", "SUGGESTION")][-8:]
    lines = []
    if pend:
        lines.append(f"NEEDS YOU — {len(pend)} pending approval(s):")
        for d in pend:
            lines.append(f"\n[{d['token']}] {d.get('summary','?')}  (agent: {d.get('agent','?')}; expires {d.get('expires','?')})")
            lines.append(f"  why: {d.get('why','?')}")
            lines.append(f"  risk: {d.get('risk','?')}")
            lines.append("  steps: " + " ; ".join(d.get("steps", [])))
            lines.append("  rollback: " + " ; ".join(d.get("rollback", [])))
    else:
        lines.append("Nothing pending approval.")
    if sugg:
        lines.append(f"\nSUGGESTIONS for a session on the box — {len(sugg)} (not approvable from here; decline(token) to clear one):")
        for d in sugg:
            lines.append(f"  [{d['token']}] {d.get('summary','?')} (filed {str(d.get('created',''))[:10]})")
            lines.append(f"    {d.get('what_a_session_could_do') or d.get('why','')}")
    if other:
        lines.append("\nRecent (not pending):")
        for d in other:
            lines.append(f"  [{d['token']}] {d.get('status')}: {d.get('summary','?')}" + (f" — {d['reason']}" if d.get("reason") else ""))
    try:
        tail = LEDGER.read_text().strip().splitlines()[-6:]
        if tail:
            lines.append("\nLedger (last 6):\n  " + "\n  ".join(tail))
    except OSError:
        pass
    return "\n".join(lines)


def _request(kind: str, arg: str, caller: str, extra: dict | None = None) -> str:
    who = (caller or "").lower()
    if who not in APPROVERS:
        return f"Refused: {who or 'this account'} is not an approver."
    if not re.fullmatch(r"[a-z0-9]{1,16}", arg):
        return "Refused: bad token."
    req = {"by": who, "at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), **(extra or {})}
    try:
        (APPROVALS_DIR / f"req-{kind}-{arg}.json").write_text(json.dumps(req))
    except OSError as e:
        return f"Could not queue the request: {e}"
    return "queued"


def approve(token: str, caller: str) -> str:
    """Approve a PENDING proposal by token. The runner re-checks preconditions and
    executes ONLY the recorded steps, then notifies the operator."""
    token = token.strip().lower()
    d = {x["token"]: x for x in _load_proposals()}.get(token)
    if not d:
        return f"No proposal with token {token}. Use pending() to list them."
    if d.get("status") != "PENDING":
        return f"[{token}] is {d.get('status')}, not pending."
    r = _request("approve", token, caller)
    if r != "queued":
        return r
    return (f"Approved [{token}] {d.get('summary','')}. The runner will re-check preconditions and "
            "execute within a minute; a result notification goes to the operator. Call pending() to see the outcome.")


def decline(token: str, caller: str, reason: str = "") -> str:
    """Decline a proposal or clear a suggestion."""
    token = token.strip().lower()
    r = _request("decline", token, caller, {"reason": reason[:300]})
    return f"Declined [{token}]." if r == "queued" else r


def run_agent(name: str, caller: str) -> str:
    """Start one of the box's agents now instead of waiting for its schedule."""
    name = name.strip().lower()
    if name not in KNOWN_AGENTS:
        return f"Unknown agent {name!r}. Known: {', '.join(KNOWN_AGENTS)}."
    r = _request("run", name, caller)
    return (f"Requested a run of {name}. Its actions are journaled and the reviewer reports them.") if r == "queued" else r
