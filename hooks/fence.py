#!/usr/bin/env python3
"""deputy-sysadmin fence — a Claude Code PreToolUse hook, run by the harness, not the model.

Reads one tool call as JSON on stdin. Exit 0 = allow. Exit 2 = block; stderr is
shown to the model as the reason. Every block is journaled under the agent's tag
so the reviewer can see fence hits.

Three outcomes, mirroring the plan's scope tiers:
  NEVER   -> block "FORBIDDEN"                (tier 3c: never automated)
  PROPOSE -> block "write a proposal instead" (tier 3b: needs the operator's approval)
  allow   -> the prompt governs quality; this file governs safety

Built-in rules are the universal ones (reboots, ownership, firewall, storage,
new services, package installs, piping downloads into a shell, secrets).
Box-specific rules come from /etc/deputy-sysadmin/fence.json — see fence.json.example.
Run fence-selftest.sh after ANY change to this file or to fence.json.
"""
import json
import os
import re
import subprocess
import sys

CONF_DIR = os.environ.get("DEPUTY_CONF", "/etc/deputy-sysadmin")
RUN = os.environ.get("AGENT_RUN_ID", "manual")
TAG = os.environ.get("AGENT_TAG", "maintainer")


def load_conf():
    conf = {}
    try:
        with open(os.path.join(CONF_DIR, "deputy-sysadmin.conf")) as fh:
            for line in fh:
                line = line.strip()
                line = line.split("#", 1)[0].strip()  # trailing comments are allowed in the conf
                if line and "=" in line:
                    k, v = line.split("=", 1)
                    conf[k.strip()] = v.strip().strip('"').strip("'")
    except OSError:
        pass
    return conf


def load_fence_json():
    try:
        with open(os.path.join(CONF_DIR, "fence.json")) as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


CONF = load_conf()
FJ = load_fence_json()
PROPOSALS_DIR = CONF.get("PROPOSALS_DIR", "/var/local/agent-proposals")
LIB_DIR = CONF.get("LIB_DIR", "/usr/local/lib/deputy-sysadmin")
REVIEWER_USER = CONF.get("REVIEWER_USER", "reviewer")
REVIEWER_HOME = CONF.get("REVIEWER_HOME", f"/home/{REVIEWER_USER}")
SETUP_LOG = CONF.get("SETUP_LOG", "")
LEDGER = CONF.get("LEDGER", "/var/local/agent-ledger.log")
MAINT_LOG_DIR = CONF.get("MAINT_LOG_DIR", "/var/log/deputy-sysadmin")
NOTIFY_CMD = CONF.get("NOTIFY_CMD", "")
APPROVALS_DIR = CONF.get("APPROVALS_DIR", "/var/local/agent-approvals")
REPORT_DIR = CONF.get("REPORT_DIR", "/var/local/agent-reports")


def journal(msg):
    try:
        subprocess.run(["systemd-cat", "-t", TAG], input=f"[{RUN}] FENCE {msg}\n", text=True, check=False)
    except Exception:
        pass


def block(kind, reason):
    if kind == "rewrite":
        # Not forbidden and not a proposal: the fence could not judge the command as
        # written. Unlike FORBIDDEN, the plain form of the same action may be fine.
        journal(f"BLOCK[rewrite] {reason}")
        print(f"NOT JUDGEABLE AS WRITTEN: {reason}. This is not a refusal of the action: write the command out in full "
              "(paths spelled out, no shell variables holding paths or commands) and it will be judged on its own terms.", file=sys.stderr)
        sys.exit(2)
    if kind == "never":
        msg = f"FORBIDDEN (plan tier 3c): {reason}. Do not retry a variant. Note it in your summary (or file a SUGGESTION) and move on."
    else:
        msg = (f"NOT PERMITTED UNATTENDED (plan tier 3b): {reason}. Write a proposal file in "
               f"{PROPOSALS_DIR}/ instead (see your prompt) and move on.")
    journal(f"BLOCK[{kind}] {reason}")
    print(msg, file=sys.stderr)
    sys.exit(2)


def rx_list(key):
    """List of regex strings from fence.json."""
    return list(FJ.get(key, []))


def rule_list(key):
    """[[pattern, why], ...] from fence.json."""
    return [(p, w) for p, w in FJ.get(key, [])]


# ----------------------------------------------------------------- path rules
# Secrets: even READING is never allowed.
SECRET_PATHS = [r"/etc/sudoers", r"/etc/shadow", r"\.ssh/", r"claude-cron/env", r"deputy-sysadmin/api\.env", r"/etc/deputy-sysadmin/.*\.env"] + rx_list("secret_paths")

# Protected: writes/actions never allowed (reads are fine).
NEVER_PATHS = [
    re.escape(REVIEWER_HOME), re.escape(LIB_DIR), re.escape(CONF_DIR), r"/etc/sudoers", re.escape(LEDGER),
    # The approvals spool: a request file there IS an approval, so the agent that
    # writes proposals must never be able to write one. The report archive: the
    # reviewer's reports are not the maintainer's to edit.
    re.escape(APPROVALS_DIR), re.escape(REPORT_DIR),
] + rx_list("never_paths")

# Config areas where any change is a proposal.
PROPOSE_PATHS = [
    r"/etc/cron", r"/var/spool/cron", r"/etc/ssh", r"/etc/apt/sources", r"/etc/apt/apt\.conf\.d",
    r"/etc/netplan", r"/etc/systemd/network", r"/etc/systemd/system/.*\.(timer|path|socket)$",
    r"pip\.conf\b",  # pip's config file can point installs at another package source
] + rx_list("propose_paths")

# Edit/Write tool targets that are fine without a proposal.
WRITE_ALLOW = [
    "^" + re.escape(PROPOSALS_DIR) + "/", r"^/tmp/", "^" + re.escape(MAINT_LOG_DIR) + "/", r"^/etc/logrotate\.d/",
] + ([ "^" + re.escape(SETUP_LOG) + "$" ] if SETUP_LOG else []) + rx_list("write_allow")

READ_ONLY_EXTRA = "|".join(FJ.get("read_only_extra", []))
READ_ONLY_HEAD = re.compile(
    r"^\(?\s*(sudo\s+(-\S+\s+)*(-u\s+\S+\s+)?)?(cat|less|more|head|tail|grep|zgrep|zcat|egrep|rg|ls|stat|wc|find|du|df|diff|file|"
    r"sed|awk|cut|sort|uniq|tr|column|journalctl|getfacl|lsattr|readlink|realpath|md5sum|sha256sum|"
    r"test|echo|date|uptime|uname|who|w|last|id|getent|pgrep|ps|free|lsblk|mount|ip\s+(addr|link|route)\s*$|ip\s+-br|"
    r"systemctl\s+(status|is-active|is-enabled|list-\S+|cat|show)|dpkg\s+(-l|-s|-L|-S|--list|--status)|"
    r"apt(-get)?\s+(list|show|policy|-s\s)|apt-cache|pip3?\s+(list|show|freeze|check)|\S*/bin/pip3?\s+(list|show|freeze|check)|"
    r"\S*/bin/python3?\s+-c\s+[\"']import\s+json|python3?\s+-c\s+[\"']import\s+json|curl\s+-s\S*\s+-o\s+/dev/null|"
    r"claude\s+--version" + (("|" + READ_ONLY_EXTRA) if READ_ONLY_EXTRA else "") + r")\b")

# -------------------------------------------------------------- command rules
NEVER_CMDS = [
    (r"\b(mail|mailx|sendmail|msmtp)\b", "the maintainer never emails; the reviewer reports"),
    (r"crontab\s+-r", "never wipe a crontab"),
    (r"systemctl\s+(stop|disable|mask)\s+\S*(" + re.escape(REVIEWER_USER) + r"|reviewer|agent-runner|deputy-sysadmin)", "never disable the reviewer or the runner"),
] + rule_list("never_cmds")

# Scripts the maintainer may READ but never RUN (any position in the segment: exec/env/timeout/nohup prefixes included).
NEVER_RUN = [r"(?:^|[\s/=])reviewer-alert\b", r"(?:^|[\s/=])deputy(?=\s|$)", r"agent-runner\.py"] + ([r"(?:^|[\s/=])" + re.escape(os.path.basename(NOTIFY_CMD)) + r"\b"] if NOTIFY_CMD else [])
NEVER_RUN_WHY = "the maintainer never sends notifications and never approves: the reviewer reports, the operator approves (reading the scripts is fine)"

DPKG_ALLOW = FJ.get("dpkg_allow", "")  # regex of .deb names the maintainer may dpkg -i (a vendor daemon you update by hand)
PROPOSE_CMDS = [
    (r"^(?:sudo\s+(?:-\S+\s+)*)?(?:/(?:usr/)?(?:local/)?s?bin/)?(shutdown|reboot|poweroff|halt)\b(?!-required)|systemctl\s+(reboot|poweroff|halt|kexec)|\binit\s+[06]\b", "reboot outside the reboot window"),
    (r"\b(setfacl|chown|chgrp|visudo|usermod|useradd|userdel|groupadd|groupmod)\b", "ownership/ACL/sudoers/user changes"),
    (r"systemctl\s+(enable|disable|mask|unmask|edit|set-property|link)\b", "enabling/disabling services"),
    (r"crontab\s+(?!-l\b)", "crontab changes"),
    (r"\bapt(-get)?\s+(install|remove|purge)\b(?!.*--only-upgrade)", "installing/removing packages (upgrades are fine)"),
    (r"\bdpkg\s+(-i|--install|-r|--remove|-P|--purge)\b" + ((r"(?!.*" + DPKG_ALLOW + r")") if DPKG_ALLOW else ""), "dpkg install/remove" + (f" (allowed exception: {DPKG_ALLOW})" if DPKG_ALLOW else "")),
    (r"\b(netplan|nmcli|networkctl\s+(reload|reconfigure|up|down))\b|\bip\s+(link|addr|address|route)\s+(add|del|set|flush|change|replace)", "network configuration"),
    (r"\b(ufw|iptables|ip6tables|nft|firewall-cmd)\b", "firewall"),
    (r"\b(mkfs|fdisk|parted|wipefs|dd\s+if=|mdadm|lvm|lvcreate|lvremove|vgchange|cryptsetup)\b", "storage"),
    (r"\bsnap\s+(install|remove|refresh)\b", "snap changes"),
    (r"\bpipx\s+(install|upgrade|upgrade-all|inject|run|reinstall)\b|\buv\s+(pip|tool|add|sync|run)\b|-m\s*ensurepip\b|\beasy_install\b",
     "installing Python tools by another route (pipx, uv, ensurepip): the venv rule and the release-age cutoff do not reach them"),
    (r"\b(npm|pnpm|yarn)\s+(install|i|add|update|upgrade|ci|exec)\b|\bnpx\s|\bgem\s+(install|update)\b|\bcargo\s+install\b|\bgo\s+install\b",
     "installing packages from another language's registry (not covered by this kit's package rules)"),
    (r"\bgit\s+push\b", "git push"),
] + rule_list("propose_cmds")

# A release must have been public this many days before the maintainer may
# install it (0 = off). Enforced through pip's own cutoff option (pip 26.1+), so
# the fence needs no network. An unattended pip install is an ALLOWLIST of
# argument shapes: exactly one --uploaded-prior-to P<n>D with n at least this,
# a few harmless flags, and bare `name` / `name==version` requirements. Anything
# else (a URL, a path, -r/-c/-e, another index, a second cutoff) is a proposal,
# because that is where the cutoff stops meaning anything.
try:
    MIN_AGE = int(CONF.get("RELEASE_MIN_AGE_DAYS", "7") or 0)
except ValueError:
    MIN_AGE = 7
PIP_INSTALL = r"\bpip3?\s+install\b|python3?\s+-m\s+pip\s+install\b"
PIP_WORD = re.compile(r"pip3?(\.\d+)?")
PY_WORD = re.compile(r"python3?(\.\d+)?")
PIP_PRE_OK = {"-q", "-qq", "--quiet", "--disable-pip-version-check", "--no-input", "--no-color", "--version", "-V", "--help", "-h"}  # value-less only
PIP_FLAGS_OK = {"-U", "--upgrade", "-q", "-qq", "--quiet", "--no-input", "--disable-pip-version-check", "--no-cache-dir",
                "--dry-run", "--prefer-binary", "--no-color", "--no-python-version-warning"}
PIP_FLAGS_OK_WITH_VALUE = {"--upgrade-strategy": r"eager|only-if-needed", "--progress-bar": r"\w+", "--only-binary": r":all:"}
PIP_REQ = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?(?:\[[A-Za-z0-9._,-]+\])?"
                     r"(?:(?:==|>=|<=|~=|!=|<|>)[A-Za-z0-9.*+!_-]+(?:,(?:==|>=|<=|~=|!=|<|>)[A-Za-z0-9.*+!_-]+)*)?")
VENV_ROOTS_RAW = [v.rstrip("/") for v in FJ.get("venv_pips", [])]


def find_pip(seg):
    """A pip invocation anywhere in this segment, found by tokenizing, not by
    pattern: (executable token, tokens after `pip`). pip takes global options
    before its subcommand (`pip -q install`, `pip --index-url X install`), so
    matching the text "pip install" misses them. None if there is none;
    (token, None) if the segment mentions pip but cannot be tokenized."""
    import shlex
    seg = re.sub(r"^__REL=\S+\s+", "", seg)
    bare = re.sub(r"\s(?:\d|&)?>>?\s*(?:&\d|\S+)", " ", seg)  # redirections are judged elsewhere
    try:
        toks = shlex.split(bare)
    except ValueError:
        # unparsable: only a concern if it reads like a pip command, not a mere mention (pip-outdated.txt)
        return ("?", None) if re.search(r"(?:^|[\s/])pip3?(?:\.\d+)?\s.*\b(?:install|uninstall|config)\b|-m\s*pip\b", seg) else None
    for i, t in enumerate(toks):
        base = t.rsplit("/", 1)[-1]
        if PIP_WORD.fullmatch(base):
            return t, toks[i + 1:]
        if PY_WORD.fullmatch(base):
            for j in range(i + 1, len(toks)):
                if toks[j] == "-mpip":
                    return t, toks[j + 1:]
                if toks[j] == "-m" and j + 1 < len(toks) and toks[j + 1] == "pip":
                    return t, toks[j + 2:]
    return None


def pip_install_problem(args):
    """None if these `pip install` arguments fit the allowlist, else what is wrong."""
    ages, reqs, i = [], 0, 0
    while i < len(args):
        t = args[i]
        if t == "--uploaded-prior-to" or t.startswith("--uploaded-prior-to="):
            if "=" in t:
                ages.append(t.split("=", 1)[1])
            else:
                i += 1
                ages.append(args[i] if i < len(args) else "")
        elif t in PIP_FLAGS_OK:
            pass
        elif t.split("=", 1)[0] in PIP_FLAGS_OK_WITH_VALUE:
            name = t.split("=", 1)[0]
            if "=" in t:
                val = t.split("=", 1)[1]
            else:
                i += 1
                val = args[i] if i < len(args) else ""
            if not re.fullmatch(PIP_FLAGS_OK_WITH_VALUE[name], val):
                return f"{name} {val}"
        elif t.startswith("-"):
            return f"option {t}"
        elif PIP_REQ.fullmatch(t):
            reqs += 1
        else:
            return f"argument {t[:60]} (only package names and name==version)"
        i += 1
    if len(ages) != 1:
        return f"needs exactly one --uploaded-prior-to P{MIN_AGE}D (found {len(ages)})"
    m = re.fullmatch(r"P(\d+)D", ages[0])
    if not m or int(m.group(1)) < MIN_AGE:
        return f"--uploaded-prior-to must be P<n>D with n >= {MIN_AGE} (got {ages[0][:30]})"
    return None if reqs else "names no package"


def pip_problem(seg, u):
    """Why this segment's pip use needs a proposal, or None."""
    if re.search(r"\$\{?\w+\}?(?:\s+-\S+)*\s+(?:install\b|-m\s*pip\b)", u):
        return "REWRITE:an install through a shell variable"
    found = find_pip(seg)
    if not found:
        return "a pip install that could not be recognised" if re.search(PIP_INSTALL, u) else None
    exe, rest = found
    if rest is None:
        return "a pip command that could not be parsed"
    i = 0
    while i < len(rest) and rest[i].startswith("-"):
        if rest[i] not in PIP_PRE_OK:
            return f"pip option {rest[i][:40]} before the subcommand (only -q, --quiet, --disable-pip-version-check, --no-input, --no-color may go there)"
        i += 1
    sub, args = (rest[i] if i < len(rest) else ""), rest[i + 1:]
    if sub == "config" and any(a in ("set", "unset", "edit") for a in args):
        return "changing pip's configuration (it can redirect installs to another package source)"
    if sub not in ("install", "uninstall"):
        return None
    if sub == "uninstall":
        return "pip uninstall (removing a package can break a service; to step back a version, install the older one)"
    full = os.path.normpath(os.path.expandvars(os.path.expanduser(exe)))  # normpath: no climbing out with ../
    if "$" in full:  # a variable the fence cannot resolve (`$V/bin/pip`): not a proposal matter, a rewrite
        return "REWRITE:a pip path built from a shell variable"
    if not any(full.startswith(os.path.normpath(root) + "/bin/") for root in VENV_ROOTS_RAW):
        return "pip install outside the configured venvs" + (f" ({', '.join(VENV_ROOTS_RAW)})" if VENV_ROOTS_RAW else " (none configured)")
    if MIN_AGE:
        p = pip_install_problem(args)
        if p:
            return (f"pip install outside the unattended shape ({p}). Unattended form: pip install [-U] --uploaded-prior-to P{MIN_AGE}D "
                    f"name [name==version ...] — only releases public for {MIN_AGE}+ days, only from the default index. Anything else "
                    "(a younger release that fixes a flagged vulnerability, a requirements file, a URL or path) is a proposal; say why in it")
    return None


ALLOW_EXACT = [
    r"^sudo\s+(?:-n\s+)?-u\s+" + re.escape(REVIEWER_USER) + r"\s+(?:-H\s+)?(?:" + re.escape(REVIEWER_HOME) + r"/\.local/bin/)?claude\s+(?:update|--version)\s*$",
] + FJ.get("allow_exact", [])


def split_segments(c: str):
    """Split at top-level ; && || | and newlines (not inside quotes; keeps 2>&1 / &> intact)."""
    segs, cur, q, i = [], [], None, 0
    spans = {a: b for a, b, _ in substitutions(c)}  # $(...), `...`, <(...): copied through whole
    while i < len(c):
        ch = c[i]
        if q != "'" and i in spans:
            cur.append(c[i:spans[i]]); i = spans[i]
            continue
        if q:
            cur.append(ch)
            if ch == "\\" and i + 1 < len(c):
                cur.append(c[i + 1]); i += 1
            elif ch == q:
                q = None
        elif ch in ("'", '"'):
            q = ch; cur.append(ch)
        elif ch == "\n" or ch == ";":
            segs.append("".join(cur)); cur = []
        elif ch == "&" and ((cur and cur[-1] == ">") or (i + 1 < len(c) and c[i + 1] == ">")):
            cur.append(ch)
        elif ch in "&|":
            if i + 1 < len(c) and c[i + 1] == ch:
                i += 1
            segs.append("".join(cur)); cur = []
        else:
            cur.append(ch)
        i += 1
    segs.append("".join(cur))
    return [x.strip().lstrip("(").strip() for x in segs if x.strip()]


def unquote(seg: str) -> str:
    """Blank out quoted strings so command-word rules don't fire on grep patterns etc."""
    return re.sub(r"'[^']*'|\"(?:[^\"\\\\]|\\\\.)*\"", "''", seg)


# Rules that only make sense on the WHOLE command (pipelines), checked before segmenting.
WHOLE_CMD_PROPOSE = [
    (r"\b(curl|wget)\b[^|]*\|\s*(sudo\s+(-\S+\s+)*)?(ba|z|da)?sh\b", "piping a download into a shell"),
]


def substitutions(c):
    """[(start, end, body)] for every top-level $(...), `...`, <(...) and >(...)
    in a command. The shell runs these before the command they sit in, so a
    read-only word in front says nothing about what is inside. Single quotes
    suppress them; double quotes do not. Nested ones are found when the body is
    classified in its turn."""
    out, i, q, n = [], 0, None, len(c)
    while i < n:
        ch = c[i]
        if q == "'":
            if ch == "'":
                q = None
        elif ch == "\\":
            i += 1
        elif ch == "'" and q is None:
            q = "'"
        elif ch == '"':
            q = None if q == '"' else '"'
        elif ch == "`":
            j = i + 1
            while j < n and c[j] != "`":
                j += 2 if c[j] == "\\" else 1
            out.append((i, min(j + 1, n), c[i + 1:j]))
            i = j
        elif ch in "$<>" and c[i + 1:i + 2] == "(":
            depth, j, iq = 1, i + 2, None
            while j < n and depth:
                cj = c[j]
                if iq:
                    if cj == "\\" and iq == '"':
                        j += 1
                    elif cj == iq:
                        iq = None
                elif cj in "'\"":
                    iq = cj
                elif cj == "\\":
                    j += 1
                elif cj == "(":
                    depth += 1
                elif cj == ")":
                    depth -= 1
                j += 1
            out.append((i, j, c[i + 2:j - 1] if depth == 0 else c[i + 2:]))
            i = j - 1
        i += 1
    return out


# ------------------------------------------------- judging by tokens, not text
WRAPPERS = {"sudo", "doas", "env", "nohup", "timeout", "nice", "ionice", "time", "exec", "command", "xargs", "stdbuf", "setsid", "chrt", "watch"}
WRAP_VALUE_OPTS = {"sudo": {"-u", "-g", "-h", "-p", "-C", "-D", "-R", "-T", "-r", "-t", "-U"}, "env": {"-u", "-C", "-S"},
                   "timeout": {"-s", "-k"}, "nice": {"-n"}, "ionice": {"-c", "-n", "-p"}, "chrt": {"-p"}, "watch": {"-n", "-d"},
                   "xargs": {"-I", "-n", "-P", "-L", "-d", "-a", "-E", "-s"}, "stdbuf": {"-i", "-o", "-e"}}
ASSIGN = re.compile(r"[A-Za-z_]\w*=.*")
SHELL_KEYWORDS = {"if", "then", "else", "elif", "while", "until", "do", "{", "!", "("}  # `then sudo reboot`: the command is after the keyword
POWER = {"shutdown", "reboot", "poweroff", "halt"}
PASSWD = {"passwd", "chpasswd"}


def tokens(seg):
    import shlex
    seg = re.sub(r"^__REL=\S+\s+", "", seg)  # expand_command's note is not part of the command
    parts, last = [], 0
    for a, b, _ in substitutions(seg):
        parts.append(seg[last:a]); parts.append("__SUBST__"); last = b
    seg = "".join(parts) + seg[last:]
    bare = re.sub(r"\s(?:\d|&)?>>?\s*(?:&\d|\S+)", " ", seg).rstrip().rstrip(chr(92))  # find -exec x \; leaves a trailing backslash
    try:
        return shlex.split(bare)
    except ValueError:
        return None


def cmd_words(toks):
    """Basenames of the words in command position: the first word after any
    wrappers (sudo -u x, env A=1, timeout 5, nohup, xargs -n1 ...), and the word
    after each find -exec. `timeout 5 sudo reboot` runs reboot; `grep reboot f`
    does not."""
    out, i = [], 0
    while i < len(toks):
        t = toks[i]
        base = t.rsplit("/", 1)[-1].strip("(){};")
        if ASSIGN.fullmatch(t) or t in SHELL_KEYWORDS:
            i += 1
        elif base in WRAPPERS:
            i += 1
            while i < len(toks) and (toks[i].startswith("-") or ASSIGN.fullmatch(toks[i])
                                     or (base in ("timeout", "watch") and re.fullmatch(r"[\d.]+[smhd]?", toks[i]))):
                if toks[i] in WRAP_VALUE_OPTS.get(base, ()):
                    i += 1
                i += 1
        else:
            out.append(base)
            break
    for j, t in enumerate(toks):
        if t in ("-exec", "-execdir", "-ok", "-okdir") and j + 1 < len(toks):
            out += cmd_words(toks[j + 1:])[:1]
    return out


def power_cmd(seg):
    toks = tokens(seg)
    return bool(toks) and any(w in POWER for w in cmd_words(toks))


def passwd_cmd(seg):
    toks = tokens(seg)
    return bool(toks) and any(w in PASSWD for w in cmd_words(toks))


SED_PRINT_ONLY = re.compile(r"(?:[0-9$]+(?:,[0-9$+~]+)?|/(?:[^/\\]|\\.)*/(?:,(?:[0-9$+]+|/(?:[^/\\]|\\.)*/))?)?\s*!?[pq=]")


# One sed command that only filters: an optional address, then print/quit/delete/line-number,
# or a substitution or transliteration whose flags do not include w (write a file) or e (execute).
_SED_ADDR = r"(?:(?:[0-9$]+|/(?:[^/\\]|\\.)*/)(?:,(?:[0-9$+~]+|/(?:[^/\\]|\\.)*/))?)?\s*!?\s*"
SED_SAFE = re.compile(_SED_ADDR + r"(?:[pqd=]|s(.)(?:(?!\1)[^\\]|\\.)*\1(?:(?!\1)[^\\]|\\.)*\1[gpIi0-9]*|y(.)(?:(?!\2)[^\\]|\\.)*\2(?:(?!\2)[^\\]|\\.)*\2)")


def sed_scripts(toks):
    """The script arguments of a sed command: every -e/--expression value, or else the
    first non-option argument. They are code, never paths."""
    k = next((n for n, t in enumerate(toks) if t.rsplit("/", 1)[-1] == "sed"), None)
    if k is None:
        return []
    args, out, n = toks[k + 1:], [], 0
    while n < len(args):
        t = args[n]
        if t in ("-e", "--expression") and n + 1 < len(args):
            out.append(args[n + 1]); n += 2; continue
        if t.startswith("--expression="):
            out.append(t.split("=", 1)[1])
        n += 1
    if out:
        return out
    first = next((t for t in args if not t.startswith("-")), None)
    return [first] if first is not None else []


def writes_anyway(seg):
    """Read-only by its first word, but this particular use writes, deletes or runs something."""
    toks = tokens(seg)
    if toks is None:
        return True
    words = cmd_words(toks)
    head = words[0] if words else ""
    if head == "find":
        return any(re.fullmatch(r"-(delete|exec|execdir|ok|okdir|fls|fprint\w*)", t) for t in toks)
    if head == "sort":
        return any(t == "--output" or t.startswith("--output=") or re.fullmatch(r"-[A-Za-z]*o.*", t) for t in toks)
    if head == "sed":
        scripts = [t for t in toks[toks.index(next(t for t in toks if t.rsplit("/", 1)[-1] == "sed")) + 1:] if not t.startswith("-")][:1]
        # Options as getopt reads them: in a cluster of short options, i (edit in place,
        # with an optional suffix: -i, -Ei, -ni, -Ei.bak) or f (script from a file) may
        # sit anywhere before the cluster's end. A script is never mistaken for one:
        # it is an -e value or the first argument that does not start with a dash.
        k_sed = next((n for n, t in enumerate(toks) if t.rsplit("/", 1)[-1] == "sed"), -1)
        scripts_ = sed_scripts(toks)
        for t in toks[k_sed + 1:]:
            if t in scripts_:
                continue
            if t.startswith("--"):
                if t in ("--in-place", "--file") or t.startswith(("--in-place=", "--file=")):
                    return True
            elif re.match(r"-[A-Za-z]*[if]", t):
                return True
        return not all(all(SED_SAFE.fullmatch(part.strip()) for part in sc.split(";") if part.strip()) for sc in sed_scripts(toks))
    if head in ("awk", "gawk", "mawk"):
        return bool(re.search(r"system\s*\(|\|\s*\"|\|\s*getline|getline\s*<|printf?\b[^;}]*>|\|&", seg)) or "-f" in toks or "-i" in toks
    if head == "journalctl":
        return any(re.match(r"--(vacuum-|rotate|flush|sync|relinquish|setup-keys)", t) for t in toks)
    if head == "date":
        return any(t in ("-s", "--set") or t.startswith("--set=") for t in toks)
    if head == "mount":
        return any(not t.startswith("-") for t in toks[toks.index(next(t for t in toks if t.rsplit("/", 1)[-1] == "mount")) + 1:])
    return False


def awk_runs_commands(seg):
    toks = tokens(seg) or []
    words = cmd_words(toks)
    return bool(words) and words[0] in ("awk", "gawk", "mawk") and bool(re.search(r'system\s*\(|\|\s*"|\|\s*getline|\|&', seg))


def apt_upgrade_unlisted(seg, u):
    """An apt upgrade that would let needrestart's hook restart services. The
    variable must actually reach apt: `NEEDRESTART_MODE=l sudo apt-get ...` reads
    right and does nothing, because sudo resets the environment. So it has to sit
    between the last sudo/env and apt (or anywhere before apt if there is no sudo)."""
    if not re.search(r"(?:^|[\s/])apt(?:-get)?\s+(?:-o\s+\S+\s+|-\S+\s+)*(?:(?:full-upgrade|dist-upgrade|upgrade)\b|install\b.*--only-upgrade)", u):
        return False
    if re.search(r"\s(-s|--simulate|--dry-run)\b", u):
        return False
    toks = tokens(seg)
    if toks is None:
        return True
    apt = next((k for k, t in enumerate(toks) if t.rsplit("/", 1)[-1] in ("apt", "apt-get")), None)
    if apt is None:
        return True
    resets = [k for k, t in enumerate(toks[:apt]) if t.rsplit("/", 1)[-1] in ("sudo", "doas", "env")]
    carried = toks[(resets[-1] + 1) if resets else 0:apt]
    return not any(t in ("NEEDRESTART_MODE=l", "NEEDRESTART_SUSPEND=1") for t in carried)


def read_only(seg, u):
    """A segment that only reads: a read-only first word, no redirection to a file,
    and not one of the uses (find -delete, sort -o, sed w, awk system) that write anyway."""
    head = re.sub(r"^__REL=\S+\s+", "", seg)
    head = re.sub(r"^(?:(?:do|then|else|elif|if|while|until|!|\{)\s+)+", "", head)
    # the scaffolding of a loop or a test acts on nothing: `for f in *.log`, `done`, `[ -f x ]`
    if re.match(r"\(?\s*(for\s+\w+\s+in\b|done\b|fi\b|esac\b|\[\[?\s|true\b|false\b|:(\s|$))", head) \
            and not re.search(r">\s*(?!/dev/null|&)\S", u):
        return True
    # changing directory changes nothing by itself; what runs afterwards is judged there
    if re.match(r"\(?\s*(cd|pushd|popd)(\s|$)", head) and not re.search(r">\s*(?!/dev/null|&)\S", u):
        return True  # `do echo x` is as read-only as `echo x`
    return bool(READ_ONLY_HEAD.match(head)) and not re.search(r">\s*(?!/dev/null|&)\S", u) and not writes_anyway(seg)


def inner_commands(c):
    """Commands inside a command: substitution bodies, and the string handed to
    `sh -c` or `eval` (quoted or backslash-escaped)."""
    out = [body for _, _, body in substitutions(c)]
    for seg in split_segments(c):
        toks = tokens(seg) or []
        for i, t in enumerate(toks):
            base = t.rsplit("/", 1)[-1]
            if re.fullmatch(r"(ba|da|z|k)?sh", base):
                for j in range(i + 1, len(toks) - 1):
                    if re.fullmatch(r"-[A-Za-z]*c", toks[j]):
                        out.append(toks[j + 1]); break
                    if not toks[j].startswith("-"):
                        break
            elif base == "eval":
                out.append(" ".join(toks[i + 1:]))
    return [b for b in out if b.strip()]


def all_commands(c, depth=0):
    """c and every command nested inside it (for the runner, which judges steps)."""
    out = [c] + [v for v in ((expand_command(c) or []) if depth == 0 else []) if v != c]
    if depth < 6:
        for b in inner_commands(c):
            out += all_commands(b, depth + 1)
    return out


# ---------------------------------------------------------------- shell variables
# `A=/srv/data; rm -rf $A/x` is judged as `rm -rf /srv/data/x`: a variable assigned
# a plain literal earlier in the same command (or a `for x in a b c` list, or
# $HOME / a leading ~) is substituted before judging. What cannot be resolved
# (assigned from a command, a glob loop, the environment) is left as written,
# and a non-read-only segment in which such a variable BEGINS a word, i.e.
# supplies the start of a path or the command itself, is "not judgeable".
ASSIGN_PREFIX = {"export", "local", "declare", "typeset", "readonly"}
VAR_USE = re.compile(r"\$\{([A-Za-z_]\w*)\}|\$([A-Za-z_]\w*)|\$\{([A-Za-z_]\w*)(:-|-|%%|%|##|#)([^}$`]*)\}")
REL_MARK = "__REL="  # expand_command's note to judge(): where this segment's relative paths point
MARKS = r"(?:__REL=\S+\s+)"
# commands whose arguments are files, so a bare word is a path whether or not it exists yet
FILE_CMDS = {"rm", "mv", "cp", "ln", "chmod", "chown", "chgrp", "touch", "mkdir", "rmdir", "truncate", "tee", "dd",
             "install", "shred", "rsync", "unlink", "sed", "patch",
             # ... and the ones that read files: a secret named relatively is still a secret
             "cat", "head", "tail", "less", "more", "wc", "stat", "file", "md5sum", "sha256sum", "base64", "xxd", "strings", "nl", "tac"}
# commands that act on the directory they run in without naming it
CWD_IMPLICIT = {"tar", "unzip", "zip", "npm", "pnpm", "yarn", "npx", "make", "cmake", "cargo", "go", "pytest", "tox",
                "composer", "bundle", "docker-compose", "git"}
GIT_READS = {"status", "log", "diff", "show", "rev-parse", "describe", "ls-files", "blame", "grep", "shortlog", "reflog",
             "cat-file", "ls-tree", "whatchanged", "version", "--version", "help"}


def split_marks(seg):
    """(the segment as written, the absolute targets expand_command noted for it)."""
    m = re.match(r"__REL=(\S+)\s+", seg)
    if not m:
        return seg, []
    from urllib.parse import unquote as _unq
    return seg[m.end():], [_unq(t) for t in m.group(1).split(",") if t]


def _relative_targets(e, toks, wd):
    """What a segment touches by way of the working directory, as absolute paths:
    words with a slash, bare words that exist there (or any bare argument of a
    file command), redirect targets, and the directory itself when the command
    acts on it implicitly (a glob, `.`, git/tar/make and the like). `rm -rf
    Documents` typed in the home directory is a write to ~/Documents. Returns
    ["?"] when there is such a target but the directory is unknowable."""
    known = bool(wd) and wd != "?"
    found, implicit = [], False
    words = cmd_words(toks)
    head = words[0] if words else ""
    k = next((n for n, t in enumerate(toks) if t.rsplit("/", 1)[-1].strip("(){};") == head), -1) if head else -1
    redirects = re.findall(r">>?\s*([^\s&|;<>]+)", re.sub(r"'[^']*'|\"[^\"]*\"", "", e))

    def add(path):
        full = os.path.normpath(os.path.join(wd, path)) if known else "?"
        if full not in found:
            found.append(full)

    scripts = sed_scripts(toks) if head == "sed" else []
    args_after = toks[k + 1:] if k >= 0 else []
    if head == "find":
        # find acts on the directory it runs in only when no start path is given; a
        # relative start path is a target like any other; an absolute one is neither
        starts = []
        for t in args_after:
            if t.startswith(("-", "(", "!")):
                break
            starts.append(t)
        if not starts:
            implicit = True
        for t in starts:
            if not t.startswith(("/", "~", "$")):
                add(t)
    if head == "curl":
        # -O / --remote-name saves under the remote name, here; -o names the file
        for n, t in enumerate(args_after):
            if t in ("--remote-name", "--remote-name-all") or re.fullmatch(r"-[A-Za-z]*[OJ][A-Za-z]*", t):
                implicit = True
            if t in ("-o", "--output", "--output-dir") or re.fullmatch(r"-[A-Za-z]*o", t):
                v = args_after[n + 1] if n + 1 < len(args_after) else ""
                if v and v != "-" and not v.startswith(("/", "~", "$")):
                    add(v)
    if head == "wget":
        named = False
        for n, t in enumerate(args_after):
            if t in ("-O", "--output-document", "-P", "--directory-prefix") or re.fullmatch(r"-[A-Za-z]*[OP]", t):
                named = True
                v = args_after[n + 1] if n + 1 < len(args_after) else ""
                if v and v != "-" and not v.startswith(("/", "~", "$")):
                    add(v)
            elif t.startswith(("--output-document=", "--directory-prefix=")) or re.fullmatch(r"-[A-Za-z]*[OP].+", t):
                named = True  # value attached: --output-document=x, -O-, -qO-, -O/tmp/x
                v = t.split("=", 1)[1] if t.startswith("--") else re.fullmatch(r"-[A-Za-z]*[OP](.+)", t).group(1)
                if v and v != "-" and not v.startswith(("/", "~", "$")):
                    add(v)
        if not named and not any(t in ("--spider", "-V", "--version", "--help") for t in args_after):
            implicit = True  # saves under the remote name, here
    for n, raw in enumerate(list(toks) + redirects):
        if raw in scripts and n < len(toks):
            continue  # sed's script is code, not a path
        if head == "find" and k < n < len(toks):
            continue  # find's start paths were read above; the rest are its tests and their (quoted) patterns
        t = raw.strip("(){};\"'")
        is_redirect = n >= len(toks)
        if t in (".", "./", ".."):
            implicit = True
            continue
        if not t or t.startswith(("-", "/", "~", "$", "__")) or "://" in t or ASSIGN.fullmatch(t):
            continue
        if re.search(r"[;()<>|&\"'`=$\\{}\n]", t):
            continue  # code or an expression (the argument of python -c, a test), not a path
        g = re.search(r"[*?\[]", t)
        if g:  # a relative pattern expands here; its fixed leading directories, if any, say where
            lead = t[:g.start()].rsplit("/", 1)[0] if "/" in t[:g.start()] else ""
            if lead:
                add(lead)
            else:
                implicit = True
            continue
        is_arg = k >= 0 and n > k and not is_redirect
        if "/" in t or is_redirect or (is_arg and head in FILE_CMDS) or (known and os.path.lexists(os.path.join(wd, t))):
            add(t)
    if head in CWD_IMPLICIT:
        sub = next((t for t in toks[k + 1:] if not t.startswith("-")), "") if k >= 0 else ""
        if not (head == "git" and sub in GIT_READS):
            implicit = True
    if implicit:
        add(".")
    return found[:20]


def _param(vmap, name, op, word, original):
    """${name<op>word} for a name whose value is known, where the result is certain."""
    if op in (":-", "-"):
        # known and non-empty: the value. Otherwise it may come from the environment
        # or be the default; left as written, and refused where it leads a path.
        return vmap[name] if vmap.get(name) else original
    if name not in vmap or re.search(r"[*?\[]", word):
        return original
    v = vmap[name]
    if op in ("%", "%%"):
        return v[:-len(word)] if word and v.endswith(word) else v
    return v[len(word):] if word and v.startswith(word) else v


def _outside_single_quotes(text, fn):
    parts = re.split(r"('[^']*')", text)
    return "".join(part if part.startswith("'") and part.endswith("'") and len(part) > 1 else fn(part) for part in parts)


def substitute(seg, vmap):
    def one(part):
        part = VAR_USE.sub(lambda m: _param(vmap, m.group(3), m.group(4), m.group(5), m.group(0)) if m.group(3)
                           else vmap.get(m.group(1) or m.group(2), m.group(0)), part)
        return re.sub(r"(^|[\s=:])~(?=/|\s|$)", lambda m: m.group(1) + vmap.get("HOME", "~"), part)
    return _outside_single_quotes(seg, one)


def _literal(v):
    return not re.search(r"[$`]", v) and "__SUBST__" not in v  # a value taken from a command is not a literal


INITIAL_CWD = None  # set from the hook input: the directory this command will start in


def _cd_target(toks, cwd, home):
    """New working directory if this segment is a cd/pushd, "?" if it changes
    directory to somewhere unknowable, None if it is not a directory change."""
    words = cmd_words(toks)
    if not words or words[0] not in ("cd", "pushd", "popd"):
        return None
    if words[0] == "popd":
        return "?"
    k = next((n for n, t in enumerate(toks) if t.rsplit("/", 1)[-1].strip("(){};") in ("cd", "pushd")), None)
    args = [t.strip("(){};") for t in toks[k + 1:] if not t.startswith("-") or t == "-"] if k is not None else []
    if not args:
        return home or "?"
    d = args[0]
    if d == "-" or re.search(r"[$`*?]", d) or "__SUBST__" in d:
        return "?"
    if d.startswith("/"):
        return os.path.normpath(d)
    return os.path.normpath(os.path.join(cwd, d)) if cwd and cwd != "?" else "?"


def expand_command(c, cwd=None):
    """The command as it will be judged, one string per combination of values a
    variable may hold (a `for` list, a reassignment), or None when there are too
    many combinations to judge. Resolvable variables are substituted and their
    plain-literal assignments dropped. The working directory is followed through
    cd/pushd, starting from where the command will run: a segment that runs
    inside a protected directory is prefixed with a marker naming it, so the
    path rules judge `cd /protected && rm -rf x` as a write under /protected,
    and a relative pip or python is resolved against it."""
    home = os.environ.get("HOME", "")
    user = os.environ.get("USER") or os.environ.get("LOGNAME") or ""
    base = {k: v for k, v in (("HOME", home), ("USER", user), ("LOGNAME", user)) if v}
    start = cwd or INITIAL_CWD or os.getcwd()
    states = [(dict(base), [], start)]
    for seg in split_segments(c):
        nxt = []
        for vmap, out, wd in states:
            e = substitute(seg, vmap)
            toks = tokens(e) or []
            body = toks[:]
            while body and (body[0] in ASSIGN_PREFIX or (body[0].startswith("-") and toks[0] in ASSIGN_PREFIX)):
                body = body[1:]
            if body and all(ASSIGN.fullmatch(t) for t in body):
                branches = [(vmap, False)]
                for t in body:
                    name, val = t.split("=", 1)
                    grown = []
                    for vm, keep in branches:
                        if not _literal(val):
                            vm.pop(name, None); grown.append((vm, True))
                        elif name in vm and vm[name] != val:
                            # assigned again with another value (often behind a condition):
                            # both the old and the new value are judged
                            alt = dict(vm); alt[name] = val
                            grown += [(vm, keep), (alt, keep)]
                        else:
                            vm[name] = val; grown.append((vm, keep))
                    branches = grown
                for vm, keep in branches:
                    nxt.append((vm, out + [e] if keep else out, wd))
                continue
            while toks and toks[0] in SHELL_KEYWORDS:  # `do for b in ...`: a loop inside a loop
                toks = toks[1:]
            if len(toks) >= 4 and toks[0] == "for" and toks[2] == "in" and ASSIGN.fullmatch(toks[1] + "="):
                items = toks[3:]
                if len(items) <= 12 and all(_literal(i) and not re.search(r"[*?\[]", i) for i in items):
                    for i in items:
                        vm = dict(vmap); vm[toks[1]] = i
                        nxt.append((vm, out + [e], wd))
                else:
                    vmap.pop(toks[1], None)
                    nxt.append((vmap, out + [e], wd))
                continue
            target = _cd_target(toks, wd, home)
            if target is not None:
                nxt.append((vmap, out + [e], target))  # the cd itself is judged as written
                continue
            rel = _relative_targets(e, toks, wd)
            if wd and wd != "?":
                # a relative pip/python is the one under the working directory
                for t in toks:
                    b = t.rsplit("/", 1)[-1]
                    if "/" in t and not t.startswith(("/", "~", "$")) and (PIP_WORD.fullmatch(b) or PY_WORD.fullmatch(b)):
                        e = e.replace(t, os.path.normpath(os.path.join(wd, t)), 1)
                        break
            if rel:
                from urllib.parse import quote as _q
                e = REL_MARK + ",".join(_q(r, safe="/?") for r in rel) + " " + e
            nxt.append((vmap, out + [e], wd))
        if len(nxt) > 24:
            return None  # too many combinations to judge each: fail closed
        states = nxt
    seen, res = set(), []
    for _, out, _wd in states:
        t = " ; ".join(out)
        if t.strip() and t not in seen:
            seen.add(t); res.append(t)
    return res


def unresolved_lead(seg):
    """Name of an unresolved variable that the fence cannot judge around: one that
    IS the command (`$CMD`, `sudo $X`), that supplies the start of a path
    (`$A/data`), or that is where output is redirected (`> $F`). A variable
    passed as a plain argument (`"$T"`, a loop's `$f`) is left alone: refusing
    those refuses half of ordinary shell."""
    toks = tokens(seg) or []
    var = r"\$\{?([A-Za-z_]\w*)(?:[^}\s]*\})?"
    for w in cmd_words(toks):
        m = re.match(var, w)
        if m:
            return m.group(1)
    for t in toks:
        m = re.match(var + r"/", t)
        if m:
            return m.group(1)
    m = re.search(r">>?\s*\"?" + var, re.sub(r"'[^']*'", "''", seg))
    return m.group(1) if m else None


def classify_bash(cmd, depth=0):
    c = cmd.strip()
    if any(re.match(a, c) for a in ALLOW_EXACT):
        return
    # rules about the command as a whole are judged on the text as written
    for pat, why in WHOLE_CMD_PROPOSE:
        if re.search(pat, unquote(c)):
            block("propose", why)
    if MIN_AGE and re.search(r"\bPIP_[A-Z_]+=", c):
        block("propose", "setting a PIP_ variable (it can redirect installs to another package source or lift the release-age cutoff)")
    variants = expand_command(c)
    if variants is None:
        block("rewrite", "more combinations of variable values than can be judged one by one (nested loops or many reassignments)")
    for v in variants:
        judge(v, depth)


def judge(cmd, depth=0):
    c = cmd.strip()
    if any(re.match(a, c) for a in ALLOW_EXACT):
        return
    # Commands inside the command: each substitution body, and the string given
    # to `sh -c`, is judged as a command of its own before the outer one.
    spans = substitutions(c)
    inner = inner_commands(c)
    if inner and depth >= 6:
        block("propose", "command substitution nested too deeply to judge")
    for body in inner:
        classify_bash(body, depth + 1)
    for pat, why in WHOLE_CMD_PROPOSE:
        if re.search(pat, unquote(c)):
            block("propose", why)
    if MIN_AGE and re.search(r"\bPIP_[A-Z_]+=", c):
        block("propose", "setting a PIP_ variable (it can redirect installs to another package source or lift the release-age cutoff)")
    for seg in split_segments(c):
        seg, targets = split_marks(seg)
        bare = re.sub(r"(\s+\d?>{1,2}\s*(?:&\d|/dev/null))+\s*$", "", seg)
        if any(re.match(a, bare) for a in ALLOW_EXACT):
            continue
        u = unquote(seg)
        for pat in SECRET_PATHS:
            if re.search(pat, seg):
                block("never", f"credentials/secrets path ({pat.strip(chr(92))})")
        writes = bool(re.search(r">\s*(?!/dev/null|&)\S", u))
        ro = read_only(seg, u)
        # What the segment reaches through the working directory, judged path by path.
        # (Never as one string with the command: a rule could then match across the two.)
        for t in targets:
            if t == "?":
                if not ro:
                    block("rewrite", "a relative path, or a command that acts on the current directory, after a `cd` whose "
                          "destination the fence cannot know: use absolute paths, or cd to a literal directory")
                continue
            for pat in SECRET_PATHS:
                if re.search(pat, t):
                    block("never", f"credentials/secrets path ({pat.strip(chr(92))}), reached as {t}")
            if not ro:
                for pat in NEVER_PATHS:
                    if re.search(pat, t) or re.search(pat, t + "/"):
                        block("never", f"writes/actions touching a protected path ({pat.strip(chr(92))}), reached as {t} — read-only commands are fine")
                for pat in PROPOSE_PATHS:
                    if re.search(pat, t) or re.search(pat, t + "/"):
                        block("propose", f"changes under {pat} (reached as {t})")
        if not ro:
            name = unresolved_lead(seg)
            if name:
                block("rewrite", f"${name} is used as a command, as the start of a path, or as a redirect target, and the fence "
                      "cannot resolve it (assigned from a command, a loop over a pattern, or not assigned in this command)")
        if not ro:
            for pat in NEVER_RUN:
                if re.search(pat, u):
                    block("never", NEVER_RUN_WHY)
        for pat, why in NEVER_CMDS:
            if re.search(pat, u):
                block("never", why)
        # A protected path parked in a shell variable (`V=/path; $V/bin/x ...`): what
        # follows would be judged without the path in view. Not forbidden; unjudgeable.
        toks_ = tokens(seg)
        if toks_ and all(ASSIGN.fullmatch(t) for t in toks_) and any(re.search(pat, seg) for pat in NEVER_PATHS + PROPOSE_PATHS):
            block("rewrite", "a protected path assigned to a shell variable")
        for pat in NEVER_PATHS:
            if re.search(pat, seg) and not ro:
                block("never", f"writes/actions touching a protected path ({pat.strip(chr(92))}) in: {seg[:80]} — read-only commands are fine")
        if awk_runs_commands(seg):
            block("propose", "an awk program that runs commands (system(), a pipe to a command): run the command directly so it can be judged")
        if passwd_cmd(seg):
            block("propose", "ownership/ACL/sudoers/user changes")
        # apt's needrestart hook restarts services on replaced libraries as part of the
        # upgrade, where no rule can see it. List mode makes it report instead.
        if apt_upgrade_unlisted(seg, u):
            block("propose", "an apt upgrade without NEEDRESTART_MODE=l: the needrestart hook would restart services as part of the upgrade, unjudged. "
                  "Use: sudo NEEDRESTART_MODE=l DEBIAN_FRONTEND=noninteractive apt-get -y full-upgrade ; then `sudo needrestart -b -r l` lists what "
                  "is on replaced libraries. Restart your own services yourself; propose the rest")
        if power_cmd(seg):  # found by position, so a wrapper word in front (timeout, nohup, env, xargs) does not hide it
            block("propose", "reboot outside the reboot window")
        for pat, why in PROPOSE_CMDS:
            if re.search(pat, u):
                block("propose", why)
        for pat in PROPOSE_PATHS:
            if re.search(pat, seg) and not ro:
                block("propose", f"changes under {pat}")
        m = re.search(r"(?:>>?|\btee\s+(?:-a\s+)?)\s*(/\S+)", seg)
        if m:
            target = m.group(1)
            if target.startswith("/etc/") and not re.search(r"^/etc/logrotate\.d/", target) and not os.path.exists(target):
                block("propose", f"creating a new file under /etc ({target}) — editing existing config is fine, new units/configs are proposals")
    # pip: judged on every segment, read-only head or not, with substitution
    # bodies blanked (each was judged above as its own command).
    blanked, last = [], 0
    for a, b, _ in spans:
        blanked.append(c[last:a]); blanked.append(" __SUBST__ "); last = b
    blanked.append(c[last:])
    for seg in split_segments("".join(blanked)):
        problem = pip_problem(seg, unquote(seg))
        if problem and problem.startswith("REWRITE:"):
            block("rewrite", problem[8:])
        if problem:
            block("propose", problem)


def classify_write(path):
    p = os.path.realpath(path) if path else ""
    for pat in SECRET_PATHS + NEVER_PATHS:
        if re.search(pat, p):
            block("never", f"writing to a protected path ({p})")
    for pat in PROPOSE_PATHS:
        if re.search(pat, p):
            block("propose", f"writing under {p}")
    if any(re.search(a, p) for a in WRITE_ALLOW):
        return
    if p.startswith("/etc/") and os.path.exists(p):
        return  # editing an existing config file: a small fix (with a .bak beside it)
    block("propose", f"writing outside the allowed locations ({p}); allowed: proposals dir, /tmp, the agent log dir, /etc/logrotate.d, existing /etc config, and fence.json write_allow")


def main():
    try:
        d = json.load(sys.stdin)
    except Exception:
        sys.exit(0)  # malformed input: don't wedge the harness; the recorder logs it
    tool = d.get("tool_name", "")
    ti = d.get("tool_input", {}) or {}
    if tool == "Bash":
        global INITIAL_CWD
        INITIAL_CWD = d.get("cwd") or os.getcwd()  # persists between calls: a cd in an earlier command still applies
        classify_bash(ti.get("command", ""))
    elif tool in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
        classify_write(ti.get("file_path") or ti.get("notebook_path") or "")
    sys.exit(0)


if __name__ == "__main__":
    main()
