#!/bin/bash
# Shut the station down, or restart it, in an order that does not cost mail.
#
# Field (DW1IRF-5): "probably best to put shutdown button on our webmail gui
# so when a station is done in the field it will be easy for them to get a
# good shutdown."
#
# There are two separate things to protect and they need different care.
#
# The MAIL: LinBPQ writes its message database and DIRMES.SYS as it works.
# Killed mid-write, the index can end up describing messages that are not
# there. So it is stopped first, on its own, and given time to finish.
#
# The SD CARD: Linux holds written data in RAM before it reaches the card,
# and the card's controller holds it again. Power cut with those buffers
# dirty is the usual way a Pi card is wrecked -- and it takes the filesystem,
# not one file. So the data is synced and the halt is left to systemd, which
# unmounts properly.
#
# Run detached: whoever asked for this is about to lose the machine that
# answers them, so nothing here reports back. The webmail says what to
# expect before calling it.
set -u

ACTION="${1:-shutdown}"

# 0.9.245: get out of the caller's service first. The webmail and SARA FM's
# page both start this from inside their own systemd service, and
# `systemctl stop` of that service (below) kills EVERY process in it --
# this script included -- so the run would end there: LinBPQ and SARA FM
# stopped, no sync, no reboot. Re-run as a transient unit of its own, so
# stopping the caller no longer reaches it. Already root here (sudo).
if [ -z "${PAREDN_POWERDOWN_DETACHED:-}" ] && command -v systemd-run >/dev/null 2>&1; then
    exec systemd-run --quiet --collect --unit="paredn-powerdown-$$" \
        --setenv=PAREDN_POWERDOWN_DETACHED=1 "$(readlink -f "$0")" "$ACTION"
fi
LOG=/var/log/paredn-powerdown.log
exec >>"$LOG" 2>&1 || exec >/dev/null 2>&1
echo "=== $(date '+%Y-%m-%d %H:%M:%S') $ACTION requested ==="

# LinBPQ first and alone. Its stop can take a few seconds while it closes
# its databases; that wait is the whole point of doing this in order.
echo "stopping linbpq"
systemctl stop linbpq 2>/dev/null
for i in $(seq 1 20); do
    systemctl is-active --quiet linbpq || break
    sleep 1
done
systemctl is-active --quiet linbpq \
    && echo "linbpq did not stop in 20s -- going on anyway" \
    || echo "linbpq stopped"

# The modem next: it holds the sound card and the KISS listener, neither of
# which has anything to lose, but stopping it keeps the radio quiet while the
# rest comes down.
echo "stopping sara-fm"
systemctl stop sara-fm 2>/dev/null

# The webmail last, since it is what asked for this.
echo "stopping paredn-webmail"
systemctl stop paredn-webmail 2>/dev/null

# Get the writes onto the card before anything else happens.
sync
sleep 2
sync

case "$ACTION" in
    reboot)
        echo "rebooting"
        systemctl reboot
        ;;
    *)
        echo "powering off"
        # -h halts and powers down; systemd unmounts the filesystems on the
        # way, which is the part that protects the card.
        systemctl poweroff
        ;;
esac
