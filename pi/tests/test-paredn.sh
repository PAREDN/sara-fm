#!/bin/bash
# Tests for the station setup libraries.
#
#     bash pi/tests/test-paredn.sh
#
# The Python side has test_offline.py; the shell side had nothing, which
# meant every release was verified by hand. These cover the parts that
# would quietly produce a station that looks configured and cannot send:
# the answers file, the generated configs, and the self-test's own checks.
#
# Nothing here touches a real station: PAREDN_CONF and the LinBPQ directory
# are pointed at a temporary tree.
set -u
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LIB="$HERE/../lib"

PASS=0; FAIL=0
ok()   { PASS=$((PASS+1)); printf '[PASS] %s\n' "$1"; }
bad()  { FAIL=$((FAIL+1)); printf '[FAIL] %s\n' "$1"; }
is()   { if [ "$2" = "$3" ]; then ok "$1"; else bad "$1 -- wanted '$3', got '$2'"; fi; }
has()  { case "$2" in *"$3"*) ok "$1" ;; *) bad "$1 -- '$3' not in output" ;; esac; }
hasnt(){ case "$2" in *"$3"*) bad "$1 -- '$3' should not be there" ;; *) ok "$1" ;; esac; }
head2(){ printf '\n== %s\n' "$1"; }

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
export PAREDN_CONF="$TMP/station.conf"
export PAREDN_CONF_DIR="$TMP"

source "$LIB/paredn-conf.sh"
source "$LIB/paredn-gen.sh"
source "$LIB/paredn-selftest.sh"

# ------------------------------------------------------------ answers file
head2 "The answers file"
conf_init >/dev/null
is "created 0600" "$(stat -c %a "$PAREDN_CONF")" "600"

conf_set CALLSIGN DW1IRF >/dev/null
conf_set LOCATOR PK04lx >/dev/null
conf_load
is "a value survives a reload" "$(conf_get CALLSIGN)" "DW1IRF"
is "a missing key falls back" "$(conf_get NOPE fallback)" "fallback"
is "an empty value falls back too" "$(conf_get EMPTY_ONE def)" "def"

conf_set CALLSIGN DX1PAR >/dev/null; conf_load
is "setting twice replaces, not appends" "$(grep -c '^CALLSIGN=' "$PAREDN_CONF")" "1"
is "...with the new value" "$(conf_get CALLSIGN)" "DX1PAR"
conf_set CALLSIGN DW1IRF >/dev/null; conf_load

conf_set KEEP_ME yes >/dev/null; conf_unset LOCATOR; conf_load
is "unset removes the key" "$(conf_get LOCATOR none)" "none"
is "...and leaves the others" "$(conf_get KEEP_ME)" "yes"
conf_unset KEEP_ME; conf_set LOCATOR PK04lx >/dev/null; conf_load

# The whole reason the file is parsed and never sourced.
head2 "A config file cannot run commands"
rm -f "$TMP/pwned"
printf 'EVIL=$(touch %s/pwned)\nCALLSIGN=DW1IRF\n' "$TMP" >> "$PAREDN_CONF"
conf_load
if [ -e "$TMP/pwned" ]; then bad "a command in the file must not run"
else ok "a command in the file does not run"; fi
is "...it is stored as literal text" "$(conf_get EVIL)" "\$(touch $TMP/pwned)"
conf_unset EVIL; conf_load

head2 "Passwords are never printed"
conf_set CMS_PASSWORD hunter2 >/dev/null
conf_set TELNET_PASSWORD swordfish >/dev/null
conf_load
out="$(conf_show)"
hasnt "conf_show hides the Winlink password" "$out" "hunter2"
hasnt "conf_show hides the mail password" "$out" "swordfish"
has   "...and says it is set" "$out" "(set)"

# --------------------------------------------------------- generated bpq32
head2 "bpq32.cfg -- a client advertises nothing"
conf_set PROFILE client >/dev/null
conf_set NODE_SSID 7 >/dev/null; conf_set BBS_SSID 4 >/dev/null
conf_set NODE_ALIAS DW1IRF >/dev/null
conf_set KISS_PORT 8105 >/dev/null
conf_load
cfg="$(gen_bpq32)"
has   "node callsign is on -7" "$cfg" "NODECALL=DW1IRF-7"
has   "nodes broadcasts off"   "$cfg" "NODESINTERVAL=0"
has   "nodes hidden"           "$cfg" "HIDENODES=1"
has   "port quality 0"         "$cfg" "QUALITY=0"
hasnt "no chat server"         "$cfg" "APPLICATION 2,CHAT"
hasnt "no digipeater"          "$cfg" "DIGIFLAG=1"
has   "mailbox on -4"          "$cfg" "APPLICATION 1,BBS,,DW1IRF-4"
has   "KISS port carried over" "$cfg" "TCPPORT=8105"
# LinBPQ rejects the whole file if any of these is missing.
for p in OBSINIT OBSMIN NODESINTERVAL L3TIMETOLIVE L4RETRIES L4TIMEOUT \
         L4DELAY L4WINDOW MAXLINKS MAXNODES MAXROUTES MAXCIRCUITS MINQUAL \
         HIDENODES ENABLE_LINKED FULL_CTEXT NODECALL NODEALIAS LOCATOR; do
    case "$cfg" in *"$p"*) : ;; *) bad "required parameter $p is missing"; p=; ;; esac
    [ -n "$p" ] || continue
done
ok "all required main-section parameters present"
is "every block is closed with ***" "$(printf '%s' "$cfg" | grep -c '^\*\*\*$')" "3"

head2 "bpq32.cfg -- portable and gateway"
conf_set PROFILE portable >/dev/null; conf_load
cfg="$(gen_bpq32)"
has "portable digipeats" "$cfg" "DIGIFLAG=1"
has "portable advertises" "$cfg" "NODESINTERVAL=60"
conf_set PROFILE gateway >/dev/null; conf_set CHAT_SSID 12 >/dev/null; conf_load
cfg="$(gen_bpq32)"
has "gateway runs chat on -12" "$cfg" "APPLICATION 2,CHAT,,DW1IRF-12"
has "gateway allows linked"    "$cfg" "ENABLE_LINKED=1"
conf_set PROFILE client >/dev/null; conf_load

head2 "bpq32.cfg -- the VARA FM port (0.9.225)"
conf_set SARA_DIR "$TMP/sara" >/dev/null; conf_load
cfg="$(gen_bpq32)"
hasnt "no VerityRF built yet: no VARA port" "$cfg" "DRIVER=VARA"
mkdir -p "$TMP/sara/verityrf"; printf '#!/bin/sh\n' > "$TMP/sara/verityrf/verityrf"; chmod +x "$TMP/sara/verityrf/verityrf"
cfg="$(gen_bpq32)"
has "VerityRF built: LinBPQ gets a VARA port"    "$cfg" "DRIVER=VARA"
has "...on SARA FM's VARA port"                  "$cfg" "ADDR 127.0.0.1 8300"
has "...as port 2"                               "$cfg" "PORTNUM=2"
conf_set VARA_ENABLE 0 >/dev/null; conf_load
cfg="$(gen_bpq32)"
hasnt "VARA_ENABLE=0 leaves it out"              "$cfg" "DRIVER=VARA"
conf_unset VARA_ENABLE; conf_unset SARA_DIR; conf_load
cfg="$(gen_bpq32)"
has "0.9.255: packet 1200 port for SARA FM's Packet tab" "$cfg" "TCPPORT=8101"
has "...and 2400"                                "$cfg" "TCPPORT=8102"
has "...as ports 3 and 4"                        "$cfg" "PORTNUM=4"
hasnt "...without ACKMODE on the packet ports"   "$(printf '%s\n' "$cfg" | sed -n '/Packet 1200/,$p')" "ACKMODE"
conf_set PACKET_ENABLE 0 >/dev/null; conf_load
cfg="$(gen_bpq32)"
hasnt "PACKET_ENABLE=0 leaves them out"          "$cfg" "TCPPORT=8101"
conf_unset PACKET_ENABLE; conf_load

# -------------------------------------------------------- generated linmail
head2 "linmail.cfg -- the mailbox settings"
conf_set OPERATOR_NAME LOT >/dev/null
conf_set QTH "Navotas City" >/dev/null
conf_set HROUTE "NCR.LUZ.PHL.ASIA" >/dev/null
conf_set HOME_BBS "DV1UK.NCR.LUZ.PHL.ASIA" >/dev/null
conf_set RMS_GATEWAYS "DV1UK-10,DX1FLR-10" >/dev/null
conf_load
lm="$(gen_linmail)"
has "H-Route is this station's area" "$lm" 'H-Route = "#NCR.LUZ.PHL.ASIA"'
has "the operator has a user record" "$lm" "DW1IRF = \"LOT^Navotas City^DV1UK.NCR.LUZ.PHL.ASIA^^"
# v0.9.133: 20492 = Expert, SYSOP, PermitEmail, PollRMS. No F_BBS: LinBPQ
# adds that itself to the record named after the station, so writing it
# ourselves claimed an intent that was not ours.
has "...with the operator flags"     "$lm" "^20492^"
has "...and the Winlink password"    "$lm" "hunter2"
has "an RMS forwarding entry"        "$lm" "RMS :"
# 0.9.147: this used to require Enabled = 1 for every station. A client
# station is deliberately manual now, so the entry exists and is OFF.
has "...present, and manual on a client station" "$lm" "Enabled = $(gen_fwd_enabled);"
has "...speaking B2"                 "$lm" "UseB2Protocol = 1"
has "...with no BBS H-address"       "$lm" 'BBSHA = ""'
has "first gateway is called"        "$lm" "C 1 DV1UK-10"
has "...then the next, after a wait" "$lm" 'PAUSE 5\r\nC 1 DX1FLR-10'

# 0.9.120: LinBPQ keeps a forwarding entry only while a user record of the
# same name exists and is marked as a BBS. Found on a real node: a generated
# config whose RMS entry was correct came back with that entry missing
# entirely, because nothing had written the record beside it.
has "the RMS entry has a user record too" "$lm" 'RMS = "RMS Gateway'
# v0.9.131: field 7 now holds the CMS password, and the flags are the full
# partner set (69652), so the shape of this line changed on purpose.
has "...marked as a BBS"                  "$lm" '^0^69652^'

# The partners from setup are entries the node can call, not just buttons on
# the mail page: each needs a user record and a forwarding entry.
conf_set FORWARD_PARTNERS "DV1UK-4:Packet mail,DX1FLR-4,RMS:Check email" >/dev/null
conf_load
lm="$(gen_linmail)"
has "a partner gets a forwarding entry"   "$lm" "DV1UK :"
has "...calling the SSID that was given"  "$lm" 'ConnectScript = "C 1 DV1UK-4"'
has "...carrying this station's area"     "$lm" 'ATCalls = "PHL"'
has "...and its hierarchical address"     "$lm" 'BBSHA = "DV1UK.NCR.LUZ.PHL.ASIA"'
has "a partner gets a user record"        "$lm" 'DV1UK = "DV1UK BBS'
has "...as a plain BBS, able to send us bulls" "$lm" 'DV1UK BBS^^DV1UK.PHL^^^^^0^69652^'
has "a second partner is there too"       "$lm" "DX1FLR :"
hasnt "a label with a space is not a station" "$lm" "MAIL :"
hasnt "...nor the second word of one"     "$lm" "EMAIL :"
hasnt "RMS in the partner list is not duplicated" "$lm" 'TOCalls = "RMS";
    ConnectScript = "C 1 RMS'
is "every BBS number is unique" \
   "$(printf '%s' "$lm" | grep -oE '\^0\^[0-9]+\^1\^0\^0\^' | sort | uniq -d | wc -l)" "0"

# ---------------------------------------------------------------------------
# 0.9.184, field (DW1IRF-5): "I also noticed in the Outbox 4 duplicate mails
# for other stations... Like the PI station is running like a BBS and not a
# standalone client station."
#
# His station had four partners, and every one of them was written with
# ATCalls = "PHL" and HRoutes = "PHL.ASIA" -- four entries each claiming
# everything bound for the Philippines. One bulletin to ALL@PHL was queued to
# all four and would have gone on the air four times. /outbox proved it: msg
# 74 against DV1UK, DX1CW, DX1FLR and DX1PAR, one message wearing four rows.
#
# The area routing belongs to the ONE uplink that routes onward -- the home
# BBS. Everyone else keeps TOCalls, so mail addressed to that station still
# forwards straight there, and claims nothing else.
#
# Both fields, because they catch different mail: ATCalls is the @BBS of a
# bulletin, HRoutes the hierarchical route of a personal address. Blanking
# one alone just moves the duplication.
head2 "the area routing goes on the home BBS alone"
_field() {   # _field <entry> <key> -- that entry's value, or EMPTY
    printf '%s' "$2" | awk -v want="$1" -v key="$3" '
        /^  [A-Z0-9][A-Z0-9-]* :$/ { cur=$1 }
        cur==want && $0 ~ ("^    " key " = ") {
            v=$0; sub(/.*= "/,"",v); sub(/";[[:space:]]*$/,"",v)
            print (v==""?"EMPTY":v); exit }'
}
conf_set HOME_BBS "DV1UK.NCR.LUZ.PHL.ASIA" >/dev/null
conf_set FORWARD_PARTNERS "DV1UK-4:Home,DX1FLR-4,DX1PAR-4,DX1CW-4" >/dev/null
conf_load
lm="$(gen_linmail)"
is "the home BBS carries the area"        "$(_field DV1UK "$lm" ATCalls)"  "PHL"
is "...and the hierarchical route"        "$(_field DV1UK "$lm" HRoutes)"  "PHL.ASIA"
is "...and this station's full H-route"   "$(_field DV1UK "$lm" HRoutesP)" "NCR.LUZ.PHL.ASIA"
for _p in DX1FLR DX1PAR DX1CW; do
    is "$_p claims no area"               "$(_field $_p "$lm" ATCalls)"  "EMPTY"
    is "...nor any hierarchical route"    "$(_field $_p "$lm" HRoutes)"  "EMPTY"
    is "...nor an H-route of its own"     "$(_field $_p "$lm" HRoutesP)" "EMPTY"
done
# The count is the thing that was wrong: four claims where there should be one.
is "exactly one entry claims the area" \
   "$(printf '%s' "$lm" | grep -c 'ATCalls = "PHL"')" "1"
# ...but every partner is still reachable, which is what TOCalls is for.
for _p in DV1UK DX1FLR DX1PAR DX1CW; do
    is "$_p is still addressable directly" "$(_field $_p "$lm" TOCalls)" "$_p"
done

# The home BBS need not be first in the list.
conf_set FORWARD_PARTNERS "DX1FLR-4,DX1CW-4,DV1UK-4:Home" >/dev/null; conf_load
lm="$(gen_linmail)"
is "the home BBS carries it wherever it sits in the list" \
   "$(_field DV1UK "$lm" ATCalls)" "PHL"
is "...and the first partner does not"  "$(_field DX1FLR "$lm" ATCalls)" "EMPTY"

# Something must always claim it. A station where nothing does has nowhere to
# queue packet mail for other stations, and that fails silently: the message
# is written, accepted, and never leaves.
conf_set HOME_BBS "" >/dev/null; conf_load
lm="$(gen_linmail)"
is "with no home BBS the first partner takes the routing" \
   "$(_field DX1FLR "$lm" ATCalls)" "PHL"
is "...and still only one does" \
   "$(printf '%s' "$lm" | grep -c 'ATCalls = "PHL"')" "1"

conf_set HOME_BBS "4I1JKA.NCR.LUZ.PHL.ASIA" >/dev/null; conf_load
lm="$(gen_linmail)"
is "a home BBS that is not a partner falls back to the first" \
   "$(_field DX1FLR "$lm" ATCalls)" "PHL"
is "...and still only one claims the area" \
   "$(printf '%s' "$lm" | grep -c 'ATCalls = "PHL"')" "1"

# A client with the one partner the installer now suggests.
conf_set HOME_BBS "DV1UK.NCR.LUZ.PHL.ASIA" >/dev/null
conf_set FORWARD_PARTNERS "DV1UK-4:Home BBS" >/dev/null; conf_load
lm="$(gen_linmail)"
is "the one-partner client still claims its area" \
   "$(_field DV1UK "$lm" ATCalls)" "PHL"
is "...exactly once" "$(printf '%s' "$lm" | grep -c 'ATCalls = "PHL"')" "1"
has "...and RMS is still there for email" "$lm" "RMS :"
is "...with RMS claiming no area of its own" "$(_field RMS "$lm" ATCalls)" "EMPTY"

conf_set FORWARD_PARTNERS "DV1UK-4:Packet mail,DX1FLR-4,RMS:Check email" >/dev/null
conf_load
lm="$(gen_linmail)"

# Without partners the file still holds the operator and RMS.
conf_set FORWARD_PARTNERS "" >/dev/null; conf_load
lm="$(gen_linmail)"
hasnt "no partners, no partner entries" "$lm" "DV1UK :"
has   "...but RMS is still there"       "$lm" "RMS :"
has   "...with its user record"         "$lm" 'RMS = "RMS Gateway'
conf_set FORWARD_PARTNERS "DV1UK-4:Packet mail,DX1FLR-4" >/dev/null; conf_load

# 0.9.147, field (DW1IRF-5): "We need to go all manual on this." An
# operator's own station should not dial out by itself; a gateway must.
conf_set PROFILE client >/dev/null; conf_set RMS_GATEWAYS "DV1UK-10" >/dev/null
conf_set FORWARD_PARTNERS "DX1FLR-4" >/dev/null; conf_load
lm="$(gen_linmail)"
is "a client station does not forward on its own" \
   "$(printf '%s' "$lm" | grep -cE '^[[:space:]]+Enabled = 1;')" "0"
is "...every entry is manual" \
   "$(printf '%s' "$lm" | grep -cE '^[[:space:]]+Enabled = 0;')" "2"
has "...but the gateways are still there to call" "$lm" "C 1 DV1UK-10"
conf_set PROFILE gateway >/dev/null; conf_load
lm="$(gen_linmail)"
is "a gateway still forwards automatically" \
   "$(printf '%s' "$lm" | grep -cE '^[[:space:]]+Enabled = 0;')" "0"
is "...on every entry" \
   "$(printf '%s' "$lm" | grep -cE '^[[:space:]]+Enabled = 1;')" "2"
conf_set PROFILE client >/dev/null; conf_load

# 0.9.134, field (DW1IRF-5): a connect script ending "ELSE PAUSE 5 C 1 RMS".
# RMS names the entry, not a station, so that line can only fail -- and last
# in the script, it is what the cycle ends on.
conf_set RMS_GATEWAYS "DV1UK-10,RMS,DX1PAR,DX1FLR-10" >/dev/null; conf_load
lm="$(gen_linmail)"
hasnt "the entry's own name is not called as a station" "$lm" "C 1 RMS"
hasnt "...nor a gateway written without its SSID"       "$lm" "C 1 DX1PAR"
has   "...and the real gateways are still called"       "$lm" "C 1 DX1FLR-10"
# 0.9.225: a VARA FM gateway is called on LinBPQ's VARA port
conf_set RMS_GATEWAYS "DV1UK-10,vara:4I1JKA-10" >/dev/null; conf_load
lm="$(gen_linmail)"
has   "a VARA: gateway is called on port 2"             "$lm" "ATT 2\\r\\nC 4I1JKA-10"
has   "...a plain one still on SARA FM's port 1"        "$lm" "C 1 DV1UK-10"
hasnt "...and the VARA: prefix isn't sent on the air"   "$lm" "VARA:4I1JKA"
# The self-test must say so on a station that already has one.
conf_set RMS_GATEWAYS "DV1UK-10,DX1FLR-10" >/dev/null; conf_load
mkdir -p "$TMP/badrms"
gen_linmail | sed 's#ConnectScript = "C 1 DV1UK-10.*#ConnectScript = "C 1 DV1UK-10\\r\\nELSE\\r\\nPAUSE 5\\r\\nC 1 RMS";#' \
    > "$TMP/badrms/linmail.cfg"
chmod 600 "$TMP/badrms/linmail.cfg"
PAREDN_CFG[LINBPQ_DIR]="$TMP/badrms"
out="$(st_check_mail 2>&1)"
has "the check names a connect script line that cannot answer" "$out" "not a station that can answer"
unset 'PAREDN_CFG[LINBPQ_DIR]'

# A station with nowhere to send email should not get a half-written entry.
conf_set RMS_GATEWAYS "" >/dev/null; conf_load
lm="$(gen_linmail)"
hasnt "no gateways means no RMS entry" "$lm" "RMS :"
has   "...but still a user record"     "$lm" "DW1IRF = "
conf_set RMS_GATEWAYS "DV1UK-10,DX1FLR-10" >/dev/null; conf_load

head2 "Generated configs are not world-readable"
gen_linmail | gen_write "$TMP/linmail.cfg"
gen_bpq32   | gen_write "$TMP/bpq32.cfg"
is "linmail.cfg is 600" "$(stat -c %a "$TMP/linmail.cfg")" "600"
is "bpq32.cfg is 600"   "$(stat -c %a "$TMP/bpq32.cfg")"   "600"
printf 'old\n' > "$TMP/keepme.cfg"
gen_linmail | gen_write "$TMP/keepme.cfg"
is "the previous file is kept as .bak" "$(cat "$TMP/keepme.cfg.bak")" "old"
# An empty generator must not blow away a working config.
printf 'important\n' > "$TMP/notempty.cfg"
true | gen_write "$TMP/notempty.cfg"
is "an empty write is refused" "$(cat "$TMP/notempty.cfg")" "important"

# ----------------------------------------------------------- the self-test
head2 "The self-test's mail checks -- a good station"
mkdir -p "$TMP/linbpq"
cp "$TMP/linmail.cfg" "$TMP/linbpq/linmail.cfg"; chmod 600 "$TMP/linbpq/linmail.cfg"
PAREDN_CFG[LINBPQ_DIR]="$TMP/linbpq"
out="$(st_check_mail 2>&1)"
hasnt "nothing fails on a generated config" "$out" "[FAIL]"
hasnt "...and nothing is flagged"           "$out" "[note]"
has   "the user record is found"            "$out" "has a mail user record"
has   "the RMS entry is found"              "$out" "RMS forwarding entry is set up"

head2 "The self-test's mail checks -- a broken station"
chmod 664 "$TMP/linbpq/linmail.cfg"
sed -i 's/^  DW1IRF = /  SOMEONE_ELSE = /' "$TMP/linbpq/linmail.cfg"
sed -i 's|^    ConnectScript = .*|    ConnectScript = "";|' "$TMP/linbpq/linmail.cfg"
sed -i 's|^  H-Route = .*|  H-Route = "#SCA.CA.USA.NOAM";|' "$TMP/linbpq/linmail.cfg"
out="$(st_check_mail 2>&1)"
has "world-readable passwords fail"      "$out" "holds your Winlink password in clear"
has "a missing user record fails"        "$out" "no user record"
has "an empty connect script fails"      "$out" "no connect script"
has "a foreign H-Route is flagged"       "$out" "probably not where this station is"

# 0.9.120: a forwarding entry with no user record of the same name is one
# LinBPQ silently drops, so the self-test has to catch it on disk.
head2 "The self-test's mail checks -- an entry LinBPQ would drop"
conf_set FORWARD_PARTNERS "DV1UK-4:Packet mail" >/dev/null; conf_load
PAREDN_CFG[LINBPQ_DIR]="$TMP/linbpq"      # conf_load reloads the array, so set it again
gen_linmail > "$TMP/linbpq/linmail.cfg"; chmod 600 "$TMP/linbpq/linmail.cfg"
out="$(st_check_mail 2>&1)"
has "a generated config keeps every entry" "$out" "every forwarding entry has the user record"
sed -i '/^  DV1UK = /d' "$TMP/linbpq/linmail.cfg"
out="$(st_check_mail 2>&1)"
has "an orphaned entry is caught" "$out" "forwarding entries LinBPQ will drop"
has "...and named so it can be fixed" "$out" "DV1UK"

head2 "The self-test on a station with no mail config at all"
rm -f "$TMP/linbpq/linmail.cfg"
out="$(st_check_mail 2>&1)"
hasnt "it says something rather than crashing" "$out" "No such file"

head2 "Which LinBPQ build each machine gets"
# The installer picks a different download per architecture. Nobody has a
# Wyse to hand when editing this, so the mapping is checked here.
arch_build() {
    case "$1" in
        aarch64|armv7l|armv6l) echo "pilinbpq" ;;
        x86_64)                echo "linbpq64" ;;
        i686|i386)             echo "linbpq" ;;
        *)                     echo "" ;;
    esac
}
is "a Raspberry Pi 4 gets the Pi build"      "$(arch_build aarch64)" "pilinbpq"
is "a 32-bit Pi gets the Pi build"           "$(arch_build armv7l)"  "pilinbpq"
is "a Wyse 3040 gets the 64-bit PC build"    "$(arch_build x86_64)"  "linbpq64"
is "an old 32-bit PC gets the i386 build"    "$(arch_build i686)"    "linbpq"
is "anything else gets no download"          "$(arch_build riscv64)" ""
# and the installer must agree with that table
INST="$HERE/../install_linbpq.sh"
if [ -f "$INST" ]; then
    for pair in "aarch64:pilinbpq" "x86_64:linbpq64" "i686:linbpq"; do
        m="${pair%%:*}"; want="${pair#*:}"
        if grep -qE "^[[:space:]]*(.*\|)?$m(\|.*)?\)[[:space:]]+BPQ_BUILD=\"$want\"" "$INST"; then
            ok "the installer maps $m to $want"
        else
            bad "the installer does not map $m to $want"
        fi
    done
    grep -q 'libbacktrace.a' "$INST" && ok "the build works around the missing libbacktrace-dev package" \
        || bad "the source build will fail at link without libbacktrace"
    grep -q 'make nomqtt' "$INST" && ok "it builds without MQTT, which needs no extra package" \
        || bad "the build pulls in MQTT unnecessarily"
fi

# --- v0.9.122: a config the station user cannot read must not look empty.
# /etc/paredn has to be made with sudo, so station.conf can end up owned by
# root at 0600: writable through sudo, unreadable by the volunteer. The old
# conf_load returned 0 with nothing in it, and a station that had answered
# every question reported no callsign.
UNREAD="$TMP/unreadable.conf"
printf 'CALLSIGN=DW1IRF\nLOCATOR=PK04lx\n' > "$UNREAD"
chmod 000 "$UNREAD"
if [ -r "$UNREAD" ]; then
    # running as root, where nothing is unreadable: the check cannot be made
    ok "unreadable config check skipped (running as root)"
else
    out="$( PAREDN_CONF="$UNREAD" bash -c '
        source "'"$HERE"'/../lib/paredn-conf.sh"
        conf_load >/dev/null 2>&1
        printf "%s" "$(conf_get CALLSIGN EMPTY)"' 2>/dev/null )"
    case "$out" in
        DW1IRF) ok "an unreadable config is repaired and read, not treated as empty" ;;
        *)      bad "an unreadable config read back as '$out' -- the station will look unconfigured" ;;
    esac
fi
chmod 600 "$UNREAD" 2>/dev/null || true

# The other half of the same fault: when it truly cannot be read -- owned by
# root with no sudo to be had -- conf_load must SAY so and return non-zero,
# never return 0 with an empty table. Checked in the source, because a test
# running unprivileged cannot create a root-owned file to try it on.
CONFLIB="$HERE/../lib/paredn-conf.sh"
if grep -q 'settings will look empty' "$CONFLIB" && \
   awk '/^conf_load\(\)/,/^}/' "$CONFLIB" | grep -q 'return 1'; then
    ok "conf_load reports failure when it truly cannot read"
else
    bad "conf_load can still return success on a config it could not read"
fi

# --- v0.9.123: the menu. Driven with scripted answers in plain-list mode,
# which is the one mode that needs no terminal.
MENU="$HERE/../paredn-menu.sh"
if [ -f "$MENU" ]; then
    bash -n "$MENU" && ok "the menu parses" || bad "the menu has a syntax error"

    grep -q 'ne 0' "$MENU" && grep -q 'not with sudo' "$MENU" \
        && ok "the menu refuses to run as root" \
        || bad "the menu does not refuse root"

    if [ "$(id -u)" -eq 0 ]; then
        # it refuses root by design, so its menu loop cannot be driven here
        ok "menu walk-through skipped (running as root)"
    else
        MCONF="$TMP/menu.conf"
        printf 'CALLSIGN=DW1IRF\nSARA_WEB_PORT=8090\nBPQ_HTTP_PORT=8080\nWEBMAIL_PORT=3000\n' > "$MCONF"
        chmod 600 "$MCONF"
        # "where to open the pages" (8), then quit (9): the one action that
        # changes nothing, and it proves the loop, the settings read and the
        # message box together.
        mout="$( printf '8\n\n9\n' | PAREDN_CONF="$MCONF" PAREDN_PLAIN=1 bash "$MENU" 2>&1 )"
        case "$mout" in
            *8090*) ok "the menu reads the station's ports" ;;
            *)      bad "the menu did not show the configured ports" ;;
        esac
        case "$mout" in
            *"Install everything"*) ok "the main menu lists installing a station" ;;
            *)                      bad "the main menu is missing its install item" ;;
        esac
    fi
else
    bad "paredn-menu.sh is missing"
fi

# --- v0.9.124: every installer's closing message must expand and succeed.
# install_pi.sh ended with ${IP:-<this-pi's-address>} inside a heredoc: the
# apostrophe opens a quote bash cannot close, so the message printed raw AND
# cat exited 1 -- which the menu and the bundle read as a failed install,
# after a successful one. Two checks, because either alone would have missed
# it: no quote inside a ${...:-default}, and no unexpanded $VAR left in what
# a heredoc actually prints.
for f in "$HERE/../install_pi.sh" "$HERE/../install_linbpq.sh" "$HERE/../paredn-setup.sh" "$HERE/../paredn-menu.sh"; do
    [ -f "$f" ] || continue
    n="$(basename "$f")"
    # An apostrophe is the hazard: it opens a quote bash cannot close inside
    # the braces. Double quotes around a command substitution in there are
    # ordinary shell and fine, so they are not flagged.
    if grep -qE "\\$\\{[A-Za-z_][A-Za-z0-9_]*:-[^}]*'" "$f"; then
        bad "$n has an apostrophe inside a \${VAR:-default} -- bash cannot close it"
    else
        ok "$n has no unclosable \${VAR:-default}"
    fi
done

# and the real thing: run install_pi.sh's closing message on its own and
# check both what it prints and what it returns
END="$TMP/ending.sh"
if sed -n '/^IP="$(hostname/,$p' "$HERE/../install_pi.sh" > "$END" 2>/dev/null && [ -s "$END" ]; then
    sed -i '1i PORT=8090\nMAIL_PORT=3000\nDIR=/tmp/sara-fm' "$END"
    endout="$(bash "$END" 2>&1)"; endrc=$?
    [ "$endrc" = 0 ] && ok "install_pi.sh's closing message exits 0" \
        || bad "install_pi.sh's closing message exits $endrc -- callers will call a good install failed"
    case "$endout" in
        *'${'*|*'bad substitution'*) bad "install_pi.sh's closing message prints unexpanded shell" ;;
        *) ok "install_pi.sh's closing message expands fully" ;;
    esac
else
    bad "could not extract install_pi.sh's closing message"
fi

# --- v0.9.125: short results must go in a msgbox, which always closes on
# Enter; long ones in a textbox whose title says Esc. A volunteer stuck in a
# box cannot tell it from a hung station.
if [ -f "$MENU" ]; then
    grep -q 'msgbox' "$MENU" && ok "the menu can show a result in a msgbox" \
        || bad "the menu has no msgbox path -- short results land in a textbox"
    grep -q 'press Esc to close' "$MENU" && ok "a scrolling box says how to close it" \
        || bad "the scrolling box does not say how to close it"

    # the choice itself, run on the real sound-card summary and a real
    # self-test, so the thresholds are checked against what they will meet
    printf '  Playback channels: Mono\n-- Auto Gain Control: off\n-- PCM playback: 100%%\n-- mixer saved\n' > "$TMP/snd.txt"
    pick() {
        local l w
        l="$(wc -l < "$1")"
        w="$(awk '{ if (length($0) > m) m = length($0) } END { print m + 0 }' "$1")"
        if [ "$l" -le 16 ] && [ "$w" -le 72 ]; then echo msgbox; else echo textbox; fi
    }
    [ "$(pick "$TMP/snd.txt")" = msgbox ] \
        && ok "the sound-card result would go in a msgbox" \
        || bad "the sound-card result would go in a textbox -- the box that trapped DW1IRF-5"
    if bash "$HERE/../paredn-selftest.sh" > "$TMP/st.txt" 2>&1 || true; then
        [ "$(pick "$TMP/st.txt")" = textbox ] \
            && ok "a self-test run would go in a scrolling textbox" \
            || bad "a self-test run would be squeezed into a msgbox"
    fi
fi

# --- v0.9.129: the station must CALL for its mail, not only when sending.
# Field (DW1IRF-5): email sent from the station went out; email sent TO it
# never arrived. FWDNewImmediately dials when something is queued, so
# sending worked -- and with RequestReverse 0 nothing ever dialled on an
# empty queue, so waiting mail sat at the CMS. RevFWDInterval is in SECONDS
# (LinBPQ compares it to time(NULL)), so minutes-as-seconds would put the
# station on the air every half minute.
POLLCONF="$TMP/poll.conf"
cat > "$POLLCONF" <<'PC'
CALLSIGN=K6IRF
HROUTE=NCR.LUZ.PHL.ASIA
HOME_BBS=DV1UK.NCR.LUZ.PHL.ASIA
FORWARD_PARTNERS=DX1FLR-4,DV1UK-4,DX1PAR-4
RMS_GATEWAYS=DV1UK-10,DX1FLR-10
OPERATOR_NAME=LOT
QTH=NAVOTAS
TELNET_PASSWORD=x
CMS_PASSWORD=y
PC
chmod 600 "$POLLCONF"
LM="$TMP/linmail.generated"
PAREDN_CONF="$POLLCONF" bash -c "source '$HERE/../lib/paredn-conf.sh'; source '$HERE/../lib/paredn-gen.sh'; conf_load; gen_linmail" > "$LM" 2>/dev/null

entry_field() {   # entry_field NAME FIELD
    sed -n "/^  $1 :/,/^  };/p" "$LM" | grep -oE "$2 = [^;]*" | head -1 | awk '{print $3}'
}

[ "$(entry_field RMS RequestReverse)" = 1 ] \
    && ok "the RMS entry asks for reverse forwarding" \
    || bad "the RMS entry does not poll -- inbound email will never arrive"

rsecs="$(entry_field RMS RevFWDInterval)"
if [ "${rsecs:-0}" -ge 300 ] && [ "${rsecs:-0}" -le 7200 ]; then
    ok "the RMS poll interval is ${rsecs}s (seconds, as LinBPQ reads it)"
else
    bad "the RMS poll interval is '${rsecs}' -- expected 300-7200 SECONDS"
fi

[ "$(entry_field DV1UK RequestReverse)" = 1 ] \
    && ok "the home BBS is polled for waiting packet mail" \
    || bad "the home BBS is never called when the queue is empty"

[ "$(entry_field DX1FLR RequestReverse)" = 0 ] \
    && ok "a partner that is not the home BBS is not polled on a timer" \
    || bad "every partner is polled -- that puts a client station on the air far too often"

# --- v0.9.130: a key missing from linmail.cfg is ZERO, not "unset".
# LinBPQ's GetIntValue returns 0 for an absent key and only MaxAge is
# guarded. With MaxRXSize absent, "FBBHeader->Size > MaxRXSize" is true for
# every message, so the station refuses all incoming mail -- politely, in
# the FBB conversation, which is why nothing else looked wrong. Field
# (DW1IRF-5): "Message Rejected by Size Limit" twice, then FS --.
for k in MaxRXSize MaxTXSize; do
    v="$(grep -oE "$k = [0-9]+" "$LM" | head -1 | awk '{print $3}')"
    if [ "${v:-0}" -ge 10000 ]; then
        ok "$k is ${v} bytes (absent would mean reject everything)"
    else
        bad "$k is '${v:-absent}' -- incoming mail will be refused on size"
    fi
done
for k in BidLifetime UserLifetime LogLifetime; do
    v="$(grep -oE "$k = [0-9]+" "$LM" | head -1 | awk '{print $3}')"
    [ "${v:-0}" -gt 0 ] && ok "$k is set (${v})" \
        || bad "$k is absent -- LinBPQ does not guard this one against 0"
done

# and the file must still parse: the comments explaining all this are inside
# the config, and libconfig is strict about what it accepts
if command -v python3 >/dev/null 2>&1; then
    braces="$(tr -cd '{}' < "$LM" | awk '{n=0; for(i=1;i<=length($0);i++){c=substr($0,i,1); n+=(c=="{")?1:-1}; print n}')"
    [ "${braces:-1}" = 0 ] && ok "the generated linmail.cfg is balanced" \
        || bad "the generated linmail.cfg has unbalanced braces"
fi

# --- v0.9.131: the field requests from DW1IRF-5 after the first real
# collect worked: fewer connect retries, flags on the forwarding records,
# the CMS password where LinBPQ looks for it first, and the mail page told
# where to find LinBPQ's log so it can show a session live.
r="$(PAREDN_CONF="$POLLCONF" bash -c "source '$HERE/../lib/paredn-conf.sh'; source '$HERE/../lib/paredn-gen.sh'; conf_load; gen_bpq32" 2>/dev/null | grep -oE '^ RETRIES=[0-9]+' | head -1 | cut -d= -f2)"
[ "${r:-9}" -le 2 ] && ok "AX.25 connect retries are ${r} (was 5)" \
    || bad "AX.25 retries are '${r}' -- a dead station is called too many times"

if PAREDN_CONF="$POLLCONF" bash -c "source '$HERE/../lib/paredn-conf.sh'; source '$HERE/../lib/paredn-gen.sh'; conf_load; gen_bpq32" 2>/dev/null | grep -qE '^\s*#'; then
    bad "bpq32.cfg contains a '#' comment -- BPQ's comment character is ';'"
else
    ok "bpq32.cfg uses ';' for comments, as BPQ requires"
fi

user_field() {   # user_field CALL N   (1-based, empty fields preserved)
    sed -n "/^  $1 = \"/p" "$LM" | head -1 | sed 's/^[^"]*"//; s/";$//' | awk -F'^' -v n="$2" '{print $n}'
}
opflags="$(user_field K6IRF 9)"
[ $(( opflags & 4 )) -ne 0 ] && ok "the operator has the Expert flag" \
    || bad "the operator record has no Expert flag (${opflags})"
pflags="$(user_field DX1FLR 9)"
for bit in 4:Expert 4096:PermitEmail 65536:RMSExpress 16:BBS; do
    b="${bit%%:*}"; n="${bit##*:}"
    [ $(( pflags & b )) -ne 0 ] && ok "a forwarding record has $n" \
        || bad "a forwarding record is missing $n (flags ${pflags})"
done
[ -n "$(user_field RMS 7)" ] && ok "the RMS record carries the CMS password" \
    || bad "the RMS record has no CMS password -- LinBPQ looks there first"

PAREDN_CONF="$POLLCONF" bash -c "source '$HERE/../lib/paredn-conf.sh'; source '$HERE/../lib/paredn-gen.sh'; conf_load; gen_webmail_config" 2>/dev/null \
    | grep -q '^LINBPQ_DIR=' \
    && ok "the mail page is told where LinBPQ's logs are" \
    || bad "no LINBPQ_DIR in the webmail config -- the live session log will find nothing"

# --- v0.9.132: the live session log needs the FBB port, because the
# BPQTermTCP handshake is only accepted there (DataSocket_ReadFBB). The
# telnet port's login sets InputLen = 0 and throws the handshake away.
fbb="$(PAREDN_CONF="$POLLCONF" bash -c "source '$HERE/../lib/paredn-conf.sh'; source '$HERE/../lib/paredn-gen.sh'; conf_load; gen_bpq32" 2>/dev/null | grep -oE 'FBBPORT=[0-9]+' | head -1 | cut -d= -f2)"
[ -n "$fbb" ] && [ "$fbb" -gt 0 ] \
    && ok "the node offers an FBB port (${fbb}) for the live session log" \
    || bad "no FBBPORT in bpq32.cfg -- the live session log cannot connect"

# --- v0.9.133: mail addressed to the station's own callsign must reach the
# operator. BBSName IS the callsign on a PAREDN station, so without
# SendBBStoSYSOPCall a message to K6IRF stays addressed to the BBS and the
# operator never sees it. Field (DW1IRF-5): a message arrived from the CMS
# intact, was stored as Msg 22, and sat there unflagged.
v="$(grep -oE 'SendBBStoSYSOPCall = [0-9]+' "$LM" | head -1 | awk '{print $3}')"
[ "${v:-0}" = 1 ] && ok "messages to the station's callsign go to the operator" \
    || bad "SendBBStoSYSOPCall is '${v:-absent}' -- inbound mail will not reach the operator"
v="$(grep -oE 'SendSYStoSYSOPCall = [0-9]+' "$LM" | head -1 | awk '{print $3}')"
[ "${v:-0}" = 1 ] && ok "system messages go to the operator too" \
    || bad "SendSYStoSYSOPCall is '${v:-absent}'"
v="$(grep -oE 'SYSOPCall = "[A-Z0-9]+"' "$LM" | head -1 | cut -d'"' -f2)"
[ -n "$v" ] && ok "the sysop callsign is set (${v})" \
    || bad "no SYSOPCall -- the redirect has nowhere to send"

# linmail.cfg is libconfig: ';' is not a comment there (bpq32.cfg is the
# other way round, and I have now made both mistakes)
if grep -qE '^\s*;' "$LM"; then
    bad "linmail.cfg contains a ';' comment -- libconfig will refuse the file"
else
    ok "linmail.cfg uses // comments, as libconfig requires"
fi

# 0.9.136, field (DW1IRF-5): an update that left the old process running.
pi_src="$(dirname "${BASH_SOURCE[0]}")/.."
has "the modem installer restarts a running service" \
    "$(cat "$pi_src/install_pi.sh")" "systemctl restart sara-fm.service"
has "...only when it was already running, so a first install still reboots" \
    "$(cat "$pi_src/install_pi.sh")" "systemctl is-active --quiet sara-fm.service"
has "...and says if it did not come back" \
    "$(cat "$pi_src/install_pi.sh")" "it did not come back up"
# 0.9.138: one word to get the menu back, and no reboot advice on an update.
has "a 'paredn' command is installed" \
    "$(cat "$pi_src/install_pi.sh")" "/usr/local/bin/paredn"
for _w in 1 0; do
    _msg="$(sed -n '/^\[ -n "\$IP" \] || IP=/,/^fi$/p' "$pi_src/install_pi.sh" |
            WAS_RUNNING=$_w IP=10.0.0.1 PORT=8090 DIR=/x bash 2>&1)"
    if [ "$_w" = 1 ]; then
        hasnt "an update does not tell a live station to reboot" "$_msg" "sudo reboot"
        has   "...and says it restarted instead"                 "$_msg" "No reboot is needed"
    else
        has   "a first install still asks for the reboot"        "$_msg" "sudo reboot"
    fi
    has "...and always prints the page address" "$_msg" "http://10.0.0.1:8090/"
done

has "the installer repairs a virtual environment that will not run" \
    "$(cat "$pi_src/install_pi.sh")" "does not run (usually because it"
has "...and installs through python -m pip, not the unrelocatable pip script" \
    "$(cat "$pi_src/install_pi.sh")" 'venv/bin/python" -m pip install hidapi'
hasnt "...so the pip script is not called directly any more" \
    "$(cat "$pi_src/install_pi.sh")" 'venv/bin/pip" install'
has "the node installer says it has NOT restarted the node" \
    "$(cat "$pi_src/install_linbpq.sh")" "has NOT been restarted"

# 0.9.144: the menu says it is starting before anything slow, so a blank
# screen on a slow link is never mistaken for a hung command.
has "the menu announces itself before it draws" \
    "$(cat "$pi_src/paredn-menu.sh")" "PAREDN station menu -- starting"

# A menu item must actually run its command.
if bash "$(dirname "${BASH_SOURCE[0]}")/test-menu-actions.sh" \
        "$(dirname "${BASH_SOURCE[0]}")/../paredn-menu.sh"; then :; else FAIL=$((FAIL+1)); fi

# The menu must show what is RUNNING, not what is on disk.
if bash "$(dirname "${BASH_SOURCE[0]}")/test-versionline.sh" \
        "$(dirname "${BASH_SOURCE[0]}")/../paredn-menu.sh"; then :; else FAIL=$((FAIL+1)); fi

# Saying Yes to the newer-version question must actually update.
if bash "$(dirname "${BASH_SOURCE[0]}")/test-handover-installs.sh" \
        "$(dirname "${BASH_SOURCE[0]}")/../paredn-menu.sh"; then :; else FAIL=$((FAIL+1)); fi

# A dialog must be tall enough to show its own reasoning.
if bash "$(dirname "${BASH_SOURCE[0]}")/test-dialogs.sh" \
        "$(dirname "${BASH_SOURCE[0]}")/../paredn-menu.sh"; then :; else FAIL=$((FAIL+1)); fi

# Updating one part must land where the services point.
if bash "$(dirname "${BASH_SOURCE[0]}")/test-syncpart.sh" \
        "$(dirname "${BASH_SOURCE[0]}")/../paredn-menu.sh"; then :; else FAIL=$((FAIL+1)); fi

# Updating from the wrong copy of the menu: its own file, because it
# builds throwaway home directories full of fake sara-fm trees.
if bash "$(dirname "${BASH_SOURCE[0]}")/test-handover.sh" \
        "$(dirname "${BASH_SOURCE[0]}")/../paredn-menu.sh"; then :; else FAIL=$((FAIL+1)); fi

# The capture level that is running vs the one that was saved.
if bash "$(dirname "${BASH_SOURCE[0]}")/test-mixer-saved.sh" \
        "$(dirname "${BASH_SOURCE[0]}")/../lib/paredn-selftest.sh"; then :; else FAIL=$((FAIL+1)); fi

# Rejoining the normal Wi-Fi must not be undone by the watcher.
if bash "$(dirname "${BASH_SOURCE[0]}")/test-rejoin.sh" \
        "$(dirname "${BASH_SOURCE[0]}")/../paredn-menu.sh"; then :; else FAIL=$((FAIL+1)); fi

# The Wi-Fi fallback has its own file: it needs a stubbed nmcli, and a
# stub in here would be in everyone else's PATH.
if bash "$(dirname "${BASH_SOURCE[0]}")/test-hotspot.sh"; then :; else FAIL=$((FAIL+1)); fi
if bash "$(dirname "${BASH_SOURCE[0]}")/test-powerdown.sh"; then :; else FAIL=$((FAIL+1)); fi

printf '\n============================================================\n'
printf '%d passed, %d failed\n' "$PASS" "$FAIL"
[ "$FAIL" = 0 ]
