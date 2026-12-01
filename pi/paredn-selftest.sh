#!/bin/bash
# Check this station over and say, in plain words, what is not right.
#
#     bash pi/paredn-selftest.sh
#
# Exit status 0 if nothing failed (notes are allowed), 1 otherwise -- so it
# can be used from a script or a scheduled check as well as by hand.
set -u
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/paredn-conf.sh
source "$HERE/lib/paredn-conf.sh"
# shellcheck source=lib/paredn-selftest.sh
source "$HERE/lib/paredn-selftest.sh"

# Where this station's parts live. Taken from the answers file when setup has
# written one, otherwise guessed from where this script is -- so the test is
# useful before any of the new setup has been run.
conf_load
[ -n "$(conf_get SARA_DIR "")" ]   || PAREDN_CFG[SARA_DIR]="$(cd "$HERE/.." && pwd)"
[ -n "$(conf_get LINBPQ_DIR "")" ] || PAREDN_CFG[LINBPQ_DIR]="$HOME/linbpq"

st_run_all
