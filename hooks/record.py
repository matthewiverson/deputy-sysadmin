#!/usr/bin/env python3
"""deputy-sysadmin recorder — Claude Code PreToolUse/PostToolUse hook, run by the harness.

Journals EVERY tool call under the agent's tag (default `maintainer`), before it
runs (pre) and after (post, with a bounded result excerpt). The model cannot
skip this; the journal is root-owned, so the record is independent of the actor.
The reviewer writes its report from this record.

Usage (from settings.json): record.py pre | record.py post
"""
import json
import os
import subprocess
import sys

RUN = os.environ.get("AGENT_RUN_ID", "manual")
TAG = os.environ.get("AGENT_TAG", "maintainer")
PHASE = sys.argv[1] if len(sys.argv) > 1 else "pre"


def journal(msg):
    subprocess.run(["systemd-cat", "-t", TAG], input=f"[{RUN}] {msg}\n", text=True, check=False)


def squash(s, n):
    s = " ".join(str(s).split())
    return s if len(s) <= n else s[: n - 1] + "…"


def long_cmd(c, whole=3000, head=1800, tail=900):
    """A command is the record: keep it whole up to `whole` characters. Past that,
    keep the start and the END (where the last step of a chain is) with the
    length and a hash of the full text between them, so the reviewer can see
    what ran last and two records of the same command can be matched."""
    import hashlib
    c = " ".join(str(c).split())
    if len(c) <= whole:
        return c
    return f"{c[:head]} …[{len(c)} chars, sha256 {hashlib.sha256(c.encode()).hexdigest()[:12]}]… {c[-tail:]}"


try:
    d = json.load(sys.stdin)
except Exception:
    journal(f"{PHASE.upper()} (unparseable hook input)")
    sys.exit(0)

tool = d.get("tool_name", "?")
ti = d.get("tool_input", {}) or {}
if tool == "Bash":
    what = long_cmd(ti.get("command", ""))
elif tool in ("Edit", "MultiEdit", "Write", "NotebookEdit"):
    what = ti.get("file_path") or ti.get("notebook_path") or "?"
    if tool == "Write":
        what += f" ({len(ti.get('content', ''))} chars)"
elif tool in ("Read", "Grep", "Glob"):
    what = squash(ti.get("file_path") or ti.get("pattern") or ti.get("path") or "", 200)
else:
    what = squash(json.dumps(ti), 200)

if PHASE == "pre":
    journal(f"PRE  {tool}: {what}")
else:
    resp = d.get("tool_response", "")
    if isinstance(resp, dict):
        rc = resp.get("exit_code", resp.get("returncode"))
        out = resp.get("stdout") or resp.get("output") or resp.get("content") or ""
        err = resp.get("stderr") or ""
        tail = squash(out, 240) + (f" | stderr: {squash(err, 160)}" if err else "")
        journal(f"POST {tool}{f' rc={rc}' if rc is not None else ''}: {what} -> {tail}")
    else:
        journal(f"POST {tool}: {what} -> {squash(resp, 300)}")
sys.exit(0)
