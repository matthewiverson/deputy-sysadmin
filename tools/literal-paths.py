#!/usr/bin/env python3
"""Print the literal absolute paths named in fence.json's secret_paths and
never_paths (entries that are plain paths, not patterns), plus a few usual
suspects in the operator's home, each tagged secret or never. install.sh tests
each as the reviewer user: a readable secret path is a warning; a readable never
path is only noted, since reading those is allowed by design.

  literal-paths.py <fence.json> <operator home> <reviewer home>
"""
import json
import re
import sys

fj, op, rv = sys.argv[1:4]
try:
    d = json.load(open(fj))
except Exception:
    d = {}
seen = []
for kind, pats in (("secret", d.get("secret_paths", []) + [op + "/.ssh", op + "/.config"]), ("never", d.get("never_paths", []) + [op + "/Documents"])):
    for pat in pats:
        lit = re.sub(r"\\(.)", r"\1", pat.lstrip("^").rstrip("$")).rstrip("/")
        if lit.startswith("/") and not re.search(r"[*+?()\[\]|{}]", lit) and not lit.startswith(rv) and lit not in seen:
            seen.append(lit)
            print(f"{kind}\t{lit}")
