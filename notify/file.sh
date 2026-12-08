#!/bin/bash
# Notify adapter: file only. Nothing leaves the box; reports collect in
# REPORT_DIR for you to read when you log in (`ls -t $REPORT_DIR | head`).
# For boxes with no outbound route, and for a first install before a channel exists.
. "$(dirname "$(readlink -f "$0")")/_common.sh"
sent file
