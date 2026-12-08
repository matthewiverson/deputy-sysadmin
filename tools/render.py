#!/usr/bin/env python3
"""Render one deputy-sysadmin template.   render.py <template> <out> <conf dir> <kit dir>

{{KEY}}                  a value from deputy-sysadmin.conf (or a default below)
{{SCOPE}} {{BOX_CHECKS}} {{REPORT_CONTRACT}}   whole files from the conf dir
{{#ADDON}}...{{/ADDON}}  kept only when that add-on is listed in ADDONS
{{^ADDON}}...{{/ADDON}}  kept only when it is not
Tags: PHONE_APPROVALS, REBOOT_WINDOW_ADDON (add-ons), NEWEST_FIRST (SETUP_LOG_NEWEST_FIRST=1).
"""
import os
import re
import sys

tpl, out, conf, kit = sys.argv[1:5]
kv = {}
for line in open(f"{conf}/deputy-sysadmin.conf"):
    line = line.split("#", 1)[0].strip()
    if "=" in line:
        k, v = line.split("=", 1)
        kv[k.strip()] = v.strip().strip('"').strip("'")
kv.setdefault("LIB_DIR", "/usr/local/lib/deputy-sysadmin")
kv.setdefault("REVIEWER_USER", "reviewer")
kv.setdefault("REVIEWER_HOME", "/home/" + kv["REVIEWER_USER"])
kv.setdefault("PROPOSALS_DIR", "/var/local/agent-proposals")
kv.setdefault("LEDGER", "/var/local/agent-ledger.log")
kv.setdefault("MAINT_LOG_DIR", "/var/log/deputy-sysadmin")
kv.setdefault("MAINT_TIME", "06:00")
kv.setdefault("REVIEW_TIME", "06:15")
kv.setdefault("REBOOT_WINDOW", "*-*-* 04:00:00")
kv.setdefault("SERVICES", "(none listed)")
kv.setdefault("PLAN_PATH", "(no plan path set)")
kv.setdefault("REPORT_DIR", "/var/local/agent-reports")
kv.setdefault("RELEASE_MIN_AGE_DAYS", "7")
kv.setdefault("PKG_HEALTH_DAYS", "7")
kv.setdefault("OPERATOR_PROFILE", "reads on a phone; effects first, commands in Details")
h, m = kv["MAINT_TIME"].split(":")
t = (int(h) * 60 + int(m) - 30) % 1440
kv["MAINT_TIME_MINUS_30"] = f"{t // 60:02d}:{t % 60:02d}"
addons = set(kv.get("ADDONS", "").split())
flags = {"PHONE_APPROVALS": "phone-approvals" in addons, "REBOOT_WINDOW_ADDON": "reboot-window" in addons,
         "NEWEST_FIRST": kv.get("SETUP_LOG_NEWEST_FIRST", "0") == "1"}


def read(name, fallback=None):
    p = f"{conf}/{name}"
    if not os.path.exists(p) and fallback:
        p = os.path.join(kit, fallback)
    return open(p).read().rstrip() if os.path.exists(p) else ""


kv["SCOPE"] = read("scope.md")
kv["BOX_CHECKS"] = read("reviewer-checks.md")
kv["REPORT_CONTRACT"] = read("report-contract.md", "reviewer/report-contract.default.md")

missing = set()


def value(mo):
    k = mo.group(1)
    if k in kv:
        return kv[k]
    missing.add(k)
    return mo.group(0)


def section(mo):
    keep = flags.get(mo.group(2), False) == (mo.group(1) == "#")
    return mo.group(3) if keep else ""


text = open(tpl).read()
for _ in range(2):  # two passes: an inserted file may itself contain tags
    text = re.sub(r"\{\{([#^])([A-Z_]+)\}\}\n?(.*?)\{\{/\2\}\}\n?", section, text, flags=re.S)
    text = re.sub(r"\{\{([A-Z_0-9]+)\}\}", value, text)
open(out, "w").write(text)
if missing:
    print(f"  WARNING: unfilled placeholders in {out}: {sorted(missing)}")
