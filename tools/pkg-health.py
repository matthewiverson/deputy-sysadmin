#!/usr/bin/env python3
"""pkg-health — is each Python package in the box's venvs still alive?

A vulnerability scan answers "does this version have a known CVE". It does not
answer "has the author walked away" or "how far behind are we". This does, by
comparing fields from the package index. It reads README text from nobody.

For every venv in fence.json `venv_pips`, for every installed package:
  ABANDONED   the project is marked `Development Status :: 7 - Inactive`,
              or the installed version was yanked,
              or its GitHub repository is archived
  MAJOR       the latest release is a major version ahead      (plan around it)
and one summary line per venv: other outdated packages, and how many have had
no release in QUIET_MONTHS (18) or more. Most quiet packages are finished, not
dead, so they are a count; --verbose names them.

Nothing from a venv is ever executed. A venv belongs to a service user, and
this runs as the operator: running its interpreter would hand that user the
operator's privileges. Installed names and versions come from the directory
names in site-packages (`name-version.dist-info`), read with `ls` under
`sudo -n` only if a plain read is refused. "Latest" comes from the index.

The GitHub archive check is rate-limited without a login, so each run checks
the GITHUB_CAP repositories checked longest ago and reuses earlier answers
for the rest; the summary says how many were covered and how many are unknown.

Run by the maintainer's wrapper before the agent starts, as the operator user;
refreshes its output at most every PKG_HEALTH_DAYS (default 7; 0 = off).
Output: REPORT_DIR/pkg-health.txt, which the maintainer cannot edit. Only
package names leave the box (to pypi.org, and api.github.com for the archive
check, capped). Everything fetched is untrusted data: fields are compared,
never followed.

  pkg-health.py              refresh if due
  pkg-health.py --force      refresh now
  pkg-health.py --print      refresh now, print, write no report
  add --verbose to name the quiet packages
"""
import datetime as dt
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

CONF_DIR = Path(os.environ.get("DEPUTY_CONF", "/etc/deputy-sysadmin"))
QUIET_MONTHS = 18
GITHUB_CAP = 50  # per run; the unauthenticated API allows 60 requests an hour


def conf():
    c = {}
    try:
        for line in (CONF_DIR / "deputy-sysadmin.conf").read_text().splitlines():
            line = line.split("#", 1)[0].strip()
            if "=" in line:
                k, v = line.split("=", 1)
                c[k.strip()] = v.strip().strip('"').strip("'")
    except OSError:
        pass
    return c


def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "deputy-sysadmin-pkg-health", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.load(r)


def listing(path):
    """Names in a directory: a plain read, else `ls` under sudo -n. Never an interpreter."""
    try:
        return os.listdir(path)
    except OSError:
        try:
            r = subprocess.run(["sudo", "-n", "/bin/ls", "-1", "--", path], capture_output=True, text=True, timeout=30)
            return r.stdout.splitlines() if r.returncode == 0 else None
        except (OSError, subprocess.TimeoutExpired):
            return None


def installed_packages(venv):
    """[(name, version)] from site-packages directory names. Runs nothing from the venv."""
    pythons = [d for d in (listing(f"{venv}/lib") or []) if re.fullmatch(r"python3(\.\d+)?", d)]
    names = None
    for d in sorted(pythons):
        found = listing(f"{venv}/lib/{d}/site-packages")
        if found is not None:
            names = (names or []) + found
    if names is None:
        return None
    pkgs = {}
    for n in names:
        m = re.fullmatch(r"(.+)-([^-]+)\.dist-info", n)
        if m:
            pkgs[m.group(1).lower().replace("_", "-")] = m.group(2)
    return sorted(pkgs.items())


def vtuple(v):
    """Leading numeric release segment, enough to tell 'behind' from 'current'."""
    m = re.match(r"\s*v?(?:\d+!)?(\d+(?:\.\d+)*)", v or "")
    return tuple(int(x) for x in m.group(1).split(".")) if m else None


def github_repo(info):
    urls = list((info.get("project_urls") or {}).values()) + [info.get("home_page") or ""]
    for u in urls:
        m = re.match(r"https?://github\.com/([\w.-]+)/([\w.-]+?)(?:\.git)?/?$", u or "")
        if m:
            return f"{m.group(1)}/{m.group(2)}".lower()
    return None


def fetch_meta(name):
    try:
        return get(f"https://pypi.org/pypi/{name}/json")
    except Exception:
        return None


def check_archives(repos, state, now_ts):
    """Check the GITHUB_CAP repos checked longest ago; keep earlier answers for the rest."""
    def lookup(repo):
        try:
            return bool(get(f"https://api.github.com/repos/{repo}").get("archived"))
        except Exception:
            return None
    due = sorted(repos, key=lambda r: state.get(r, {}).get("checked", 0))[:GITHUB_CAP]
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = dict(zip(due, pool.map(lookup, due)))
    failed = 0
    for r, a in results.items():
        if a is None:
            failed += 1  # unknown stays unknown: keep any earlier answer, do not record a check
        else:
            state[r] = {"checked": now_ts, "archived": a}
    known = sum(1 for r in repos if r in state)
    return len(due) - failed, failed, len(repos) - known


def main():
    c = conf()
    days = int(c.get("PKG_HEALTH_DAYS", "7") or 0)
    report_dir = Path(c.get("REPORT_DIR", "/var/local/agent-reports"))
    target, state_file = report_dir / "pkg-health.txt", report_dir / "pkg-health.state.json"
    flags = set(sys.argv[1:])
    verbose = "--verbose" in flags
    if not flags & {"--force", "--print"}:
        if days <= 0:
            return
        if target.exists() and time.time() - target.stat().st_mtime < days * 86400 - 3600:
            return
    try:
        venvs = json.loads((CONF_DIR / "fence.json").read_text()).get("venv_pips", [])
    except (OSError, ValueError):
        venvs = []
    try:
        state = json.loads(state_file.read_text())
    except (OSError, ValueError):
        state = {}
    now = dt.datetime.now(dt.timezone.utc)
    per_venv = {v: installed_packages(os.path.expanduser(v)) for v in venvs}
    names = sorted({n for pk in per_venv.values() if pk for n, _ in pk})
    with ThreadPoolExecutor(max_workers=8) as pool:
        meta = dict(zip(names, pool.map(fetch_meta, names)))
    repo_of = {n: github_repo(d.get("info", {})) for n, d in meta.items() if d}
    repos = sorted({r for r in repo_of.values() if r})
    checked, failed, unknown = check_archives(repos, state, int(now.timestamp()))

    lines = [f"pkg-health {now.astimezone().isoformat(timespec='minutes')} (refreshed every {days} days; fields from pypi.org and api.github.com; untrusted data)"]
    for v in venvs:
        lines.append(f"== {v}")
        pk = per_venv[v]
        if pk is None:
            lines.append("  COULD NOT READ this venv's site-packages (a plain listing and `sudo -n ls` were both refused)")
            continue
        abandoned, majors, quiet, outdated, missing = [], [], [], 0, 0
        for name, ver in pk:
            d = meta.get(name)
            if d is None:
                missing += 1
                continue
            info, releases = d.get("info", {}), d.get("releases", {})
            why = []
            if any("7 - Inactive" in cl for cl in info.get("classifiers") or []):
                why.append("marked Inactive by its author")
            files = releases.get(ver) or []
            if files and all(f.get("yanked") for f in files):
                why.append(f"installed version {ver} was yanked")
            repo = repo_of.get(name)
            if repo and state.get(repo, {}).get("archived"):
                why.append(f"repository github.com/{repo} is archived")
            if why:
                abandoned.append(f"  ABANDONED  {name} {ver}: " + "; ".join(why))
            else:
                times = [f["upload_time_iso_8601"] for fs in releases.values() for f in fs if f.get("upload_time_iso_8601")]
                if times:
                    last = dt.datetime.fromisoformat(max(times).replace("Z", "+00:00"))
                    if (now - last).days // 30 >= QUIET_MONTHS:
                        quiet.append(f"{name} (last release {last.date()})")
            have, latest = vtuple(ver), vtuple(info.get("version"))
            if have and latest and latest > have:
                if latest[0] != have[0]:
                    majors.append(f"  MAJOR      {name} {ver} -> {info.get('version')}")
                else:
                    outdated += 1
        lines += abandoned + majors
        if verbose and quiet:
            lines.append("  quiet: " + ", ".join(quiet))
        lines.append(f"  {len(pk)} packages; {len(abandoned)} abandoned, {len(majors)} a major version behind, {outdated} other outdated, "
                     f"{len(quiet)} with no release in {QUIET_MONTHS}+ months (usually finished, not dead)"
                     + (f"; {missing} not found on the index (private or renamed)" if missing else ""))
    if not venvs:
        lines.append("no venvs configured (fence.json venv_pips)")
    lines.append(f"archive check: {checked} of {len(repos)} repositories this run"
                 + (f", {failed} lookups failed" if failed else "")
                 + (f"; {unknown} never checked yet (not known to be fine; later runs rotate through them)" if unknown else "; all have an answer on file"))
    text = "\n".join(lines) + "\n"
    if "--print" in flags:
        sys.stdout.write(text)
        return
    target.write_text(text)
    state_file.write_text(json.dumps({r: state[r] for r in repos if r in state}))


if __name__ == "__main__":
    main()
