#!/bin/bash
# Shutting the station down from the webmail (0.9.161)
#
# Field (DW1IRF-5): "probably best to put shutdown button on our webmail gui
# so when a station is done in the field it will be easy for them to get a
# good shutdown."
#
# The button is only worth having if the ORDER is right, so that is what this
# tests. systemctl and sync are replaced with recorders and the script is run
# for real, which is the only way to see what it does in what order.
set -u
SCRIPT="${1:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/paredn-powerdown.sh}"
PASS=0; FAIL=0
ok()   { PASS=$((PASS+1)); printf '  ok    %s\n' "$1"; }
bad()  { FAIL=$((FAIL+1)); printf '  FAIL  %s  -- %s\n' "$1" "${2:-}"; }
check(){ if [ "$2" = "$3" ]; then ok "$1"; else bad "$1" "wanted '$3', got '$2'"; fi; }

T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
mkdir -p "$T/bin"
cat > "$T/bin/systemctl" <<'STUB'
#!/bin/bash
# is-active is asked in a loop; answer "gone" so the script does not wait.
if [ "$1" = "is-active" ]; then echo "$*" >> "$ORDER"; exit 1; fi
echo "$*" >> "$ORDER"
STUB
printf '#!/bin/bash\necho sync >> "$ORDER"\n' > "$T/bin/sync"
printf '#!/bin/bash\necho "sleep $1" >> "$ORDER"\n' > "$T/bin/sleep"
printf '#!/bin/bash\nexit 0\n' > "$T/bin/date"
# 0.9.245: systemd-run records that the script left its caller's service,
# then runs it the way systemd would (the env it was given, no caller).
cat > "$T/bin/systemd-run" <<'STUB'
#!/bin/bash
echo "systemd-run $*" >> "$ORDER"
env=(); while [ "${1#--}" != "$1" ]; do
    case "$1" in --setenv=*) env+=("${1#--setenv=}") ;; esac; shift
done
exec env "${env[@]}" bash "$@"
STUB
chmod +x "$T/bin"/*

run() {   # run() <action>; leaves the recorded calls in $T/order
    ORDER="$T/order"; : > "$ORDER"
    ORDER="$ORDER" PATH="$T/bin:$PATH" bash "$SCRIPT" "$1" >/dev/null 2>&1
    grep -v '^is-active' "$ORDER" | grep -v '^sleep' | { [ "${KEEP_RUN:-}" ] && cat || grep -v '^systemd-run'; } | tr '\n' '|'
}

echo "== leaving the caller's service first (0.9.245) =="
# Started from the webmail's or SARA FM's own service, `systemctl stop` of
# that service would kill this script part way. It must re-run as a unit of
# its own before it stops anything.
GOT=$(KEEP_RUN=1 run reboot)
case "$(printf '%s' "$GOT" | cut -d'|' -f1)" in
    "systemd-run "*PAREDN_POWERDOWN_DETACHED=1*reboot) ok "it re-runs itself under systemd-run before stopping anything" ;;
    *) bad "it re-runs itself under systemd-run before stopping anything" "$GOT" ;;
esac
N=$(printf '%s' "$GOT" | tr '|' '\n' | grep -c '^systemd-run')
check "...exactly once (the detached run does not detach again)" "$N" "1"

echo "== powering the station down =="

GOT=$(run shutdown)
check "LinBPQ is stopped first, so it closes its message database" \
      "$(printf '%s' "$GOT" | cut -d'|' -f1)" "stop linbpq"
check "...then the modem, so the radio goes quiet" \
      "$(printf '%s' "$GOT" | cut -d'|' -f2)" "stop sara-fm"
check "...then the webmail, which is what asked" \
      "$(printf '%s' "$GOT" | cut -d'|' -f3)" "stop paredn-webmail"
case "$GOT" in
    *"sync|"*"sync|poweroff"*|*"sync|"*"sync|"*poweroff*) ok "...the writes are flushed before the power goes" ;;
    *) bad "...the writes are flushed before the power goes" "$GOT" ;;
esac
case "$GOT" in
    *poweroff*) ok "...and it actually powers off" ;;
    *) bad "...and it actually powers off" "$GOT" ;;
esac
# The halt must go through systemd, which unmounts the filesystems. A bare
# `poweroff -f` or a kill would skip exactly the step that protects the card.
case "$GOT" in
    *"poweroff -f"*|*halt*) bad "the halt is left to systemd, which unmounts" "$GOT" ;;
    *) ok "the halt is left to systemd, which unmounts" ;;
esac

GOT=$(run reboot)
check "a restart also stops LinBPQ first" \
      "$(printf '%s' "$GOT" | cut -d'|' -f1)" "stop linbpq"
case "$GOT" in
    *reboot*) ok "...and reboots rather than powering off" ;;
    *) bad "...and reboots rather than powering off" "$GOT" ;;
esac
case "$GOT" in
    *poweroff*) bad "...without also powering off" "$GOT" ;;
    *) ok "...without also powering off" ;;
esac

# An unknown argument must not be read as "shut down anyway".
GOT=$(run nonsense)
case "$GOT" in
    *poweroff*) ok "an unrecognised action falls back to a clean power off, not a kill" ;;
    *) bad "an unrecognised action falls back to a clean power off, not a kill" "$GOT" ;;
esac

# And the sudo rule the installer writes has to be narrow: this script, those
# two arguments, nothing else. A rule that let the webmail run anything would
# turn a convenience into a way in.
INST="$(cd "$(dirname "$SCRIPT")" && pwd)/install_pi.sh"
RULE=$(grep -n 'NOPASSWD' "$INST" | head -1)
case "$RULE" in
    *'NOPASSWD: $POWERDOWN shutdown, $POWERDOWN reboot'*)
        ok "the sudo rule names the script and its two arguments only" ;;
    *)  bad "the sudo rule names the script and its two arguments only" "$RULE" ;;
esac
grep -q 'visudo -cqf' "$INST" \
    && ok "...and is checked with visudo before being installed" \
    || bad "...and is checked with visudo before being installed"
grep -q 'install -m 440 -o root -g root' "$INST" \
    && ok "...and installed read-only, owned by root" \
    || bad "...and installed read-only, owned by root"
grep -q 'install -m 755 -o root -g root' "$INST" \
    && ok "the script itself is owned by root, so it cannot be edited and re-run" \
    || bad "the script itself is owned by root, so it cannot be edited and re-run"

printf '%s passed, %s failed\n' "$PASS" "$FAIL"
[ "$FAIL" -eq 0 ]
