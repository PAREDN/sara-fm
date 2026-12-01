#!/bin/bash
# Every run_visible / run_quiet call must pass a HEADING and then a
# COMMAND. Field (DW1IRF-5): all four Field Wi-Fi items passed the command
# as the heading, so the menu printed a banner, ran an empty command, and
# reported "Finished." A menu item that does nothing while claiming
# success is worse than one that fails.
set -uo pipefail
M="$1"; P=0; F=0
bad=0
while IFS= read -r line; do
    # the arguments after the function name
    args="${line#*run_visible }"; [ "$args" = "$line" ] && args="${line#*run_quiet }"
    # a correct call has a quoted heading followed by something else
    case "$args" in
        \"*\"\ *)  : ;;                       # "heading" command...
        \"*\"\\)   : ;;                       # "heading" \  (continued line)
        *)  echo "  bad call: $line"; bad=$((bad+1)) ;;
    esac
done < <(sed 's/#.*$//' "$M" | grep -E '(run_visible|run_quiet) ' | grep -v '()' | sed 's/^ *//')
if [ "$bad" -eq 0 ]; then P=$((P+1)); else F=$((F+1)); echo "FAIL: $bad call(s) pass a command where a heading belongs"; fi

# And the heading must not look like a command.
if grep -nE '(run_visible|run_quiet) "(sudo |bash |nmcli |systemctl )' "$M" >/dev/null; then
    F=$((F+1)); echo "FAIL: a heading starts with a command word"
    grep -nE '(run_visible|run_quiet) "(sudo |bash |nmcli |systemctl )' "$M"
else P=$((P+1)); fi

echo "$P passed, $F failed"; [ "$F" -eq 0 ]
