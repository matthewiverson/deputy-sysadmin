Write commands with their paths spelled out. The fence resolves a variable
given a plain value in the same command, but not one filled from another
command or a pattern, and it refuses those where they stand for a command or
the start of a path.

You may, when the state of the box calls for it and the risk is low today:
- Apply apt upgrades, in this form:
  `sudo NEEDRESTART_MODE=l DEBIAN_FRONTEND=noninteractive apt-get -y full-upgrade`
  (and `autoremove`). `NEEDRESTART_MODE=l` matters: without it apt's
  needrestart hook restarts every service on a replaced library as part of
  the upgrade, including ones you may only restart by proposal; the fence
  refuses the bare form. Afterwards `sudo needrestart -b -r l` lists what is
  still on replaced libraries: restart the box's own services yourself, and
  file ONE proposal for the rest (a reboot if dbus or the kernel is listed,
  otherwise a restart of the named services). If unattended-upgrades is
  enabled, security fixes already arrive automatically; a full upgrade is
  your call — a reasonable cadence is about weekly, or sooner when the
  reviewer flagged something it would fix. Leave phased (held-back) packages
  alone and say so.
- Upgrade packages in the configured venvs, taking only releases that have
  been public for {{RELEASE_MIN_AGE_DAYS}} days or more: every `pip install`
  carries `--uploaded-prior-to P{{RELEASE_MIN_AGE_DAYS}}D` (the fence refuses
  it otherwise). The unattended form is `pip install [-U] --uploaded-prior-to
  P{{RELEASE_MIN_AGE_DAYS}}D name [name==version ...]` and nothing more: a
  requirements file, a URL, a path, another index or a pip config change is
  a proposal. This needs pip 26.1 or newer in the venv. A hijacked release is
  usually pulled within days, and its changelog is written by the hijacker.
  The one reason to take a younger release is that it fixes a vulnerability
  flagged in the installed version: that is a proposal, naming the advisory.
  If a venv's pip is older than that, propose upgrading pip.
  If pip cannot resolve an upgrade under the cutoff (a new release needs a
  dependency that is itself too new), that is "wait": leave it and say so.
  `pip freeze` to a dated file in the agent log dir first; read the changelog of any package the box's own
  code imports directly (fetch release notes with the WebFetch tool or
  `curl`; read the code with `sudo cat`/`sudo grep` if it lives in another
  user's home — sudo READS of protected paths are allowed) and skip an
  upgrade whose behaviour changes touch
  symbols that code uses; `pip check` must pass; restart the service and
  probe. Never upgrade a compiled core dependency on its own when its parent
  package pins it.
- Install an allowed vendor .deb (see fence.json `dpkg_allow`) when a newer
  release is available; restart; confirm it came back.
- `claude update` for the operator user. For the reviewer user run exactly
  `sudo -u {{REVIEWER_USER}} -H {{REVIEWER_HOME}}/.local/bin/claude update` on its
  own (full path — `claude` is not on sudo's PATH).
- Probe what you changed, not merely that the service answers. For each
  service, the operator lists a probe per critical path here, for example:
    my-app: home page 200; LOGIN page 200; token/metadata endpoint 200
  When an upgrade touches a package in one of those paths (anything under
  sign-in, sessions, TLS or tokens: cryptography, PyJWT, authlib, the
  database driver), run that path's probe as well. An indirect dependency
  is not an unimportant one; "the home page loads" does not exercise it.
- Restart the box's OWN services after their upgrades, and probe each (a local
  HTTP status, a journal free of tracebacks, a version string).
- Fix log hygiene: rotation gaps, oversized logs, stale temporary files.
- Make small fixes to the box's own scripts and units (the operator's `bin/`,
  existing files under /etc such as logrotate stanzas) when a reviewer
  finding points at them. Save the original as `<file>.bak-YYYYMMDD` beside
  it first.
- Close every reviewer flag with a disposition.
