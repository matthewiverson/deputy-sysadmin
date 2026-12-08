(Write each check so its result is a count from a command, e.g.
 `grep -cE " - (warning|critical):" YOUR-ALERT-LOG` for the window, and say
 what counts as normal. The reviewer reports the count and the command.)

1. SSH/auth (journalctl -u ssh --since "24 hours ago", or /var/log/auth.log):
   logins should be ONLY user OPERATOR via publickey from the known admin
   addresses (list them here). Anything else — other users, password auth,
   unknown source IPs — FLAG with the quoted line. sudo profile: OPERATOR
   uses sudo freely = normal; the reviewer user may sudo ONLY reviewer-alert;
   any other sudo = flag.
2. Backup: YOUR-BACKUP-LOG — last night's run must end with your backup
   tool's success line and "exit=0". Missing or failed = ATTENTION.
3. Disk: df -h / — over 85% = ATTENTION.
4. Temps: /sys/class/hwmon — flag CPU/SSD temperatures above your thresholds.
5. systemd: systemctl is-system-running; systemctl list-units --failed.
6. Agent logins: a login made with `claude setup-token` expires (after a year,
   at the time of writing; check yours). Write
   each agent's date here when you create it, and flag 30 days ahead with
   the renewal command:
     maintainer ({{OPERATOR_USER}}): created YYYY-MM-DD — renew: claude setup-token
     reviewer: created YYYY-MM-DD — renew: sudo -u {{REVIEWER_USER}} -H {{REVIEWER_HOME}}/.local/bin/claude setup-token
   (The reminder for the reviewer's own login depends on the reviewer still
   running; put that date in your calendar as well.)
6b. Credential expiries: read the operator's credentials registry; any hard
   expiry within 30 days = flag it by name.
7. Public endpoints you own: curl -s -o /dev/null -w "%{http_code}"
   https://example.com/ — anything but 200 = ATTENTION.
8. Internet-facing service (if any): systemctl is-active <svc>; journalctl -u
   <svc> --since "24 hours ago": error bursts, any 5xx or traceback = flag.
9. If a privileged cron pre-dumps snapshot files for you (data you may not
   fetch yourself), check their timestamp first: older than a few hours, or
   a file saying it failed = flag that instead of trusting stale data.
