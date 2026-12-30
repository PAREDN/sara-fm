#!/bin/bash
# Generate each component's config from /etc/paredn/station.conf.
#
# Nobody hand-edits bpq32.cfg. The volunteer answers questions once; these
# functions turn the answers into the files LinBPQ and the webmail read.
#
# Three station profiles, because most volunteers are not running
# infrastructure:
#
#   client     SARA FM, a mailbox of their own, webmail, forwarding out to
#              the network's gateways. Nothing advertised, nothing inbound.
#              This is a go-kit in a car park. Six questions.
#   portable   the mountain-top case: adds the node and a digipeater, so
#              other stations can route through it while it is up there.
#   gateway    full infrastructure -- BBS on -4, RMS on -10, chat on -12,
#              inbound access for others.
#
# The SSIDs follow the PAREDN standard: -4 BBS, -10 RMS gateway, -12 chat.

# A client station still needs a node callsign (LinBPQ requires NODECALL),
# but it is never advertised: -7 keeps it clear of the mailbox on -4.
gen_nodecall()  { printf '%s-%s' "$(conf_get CALLSIGN)" "$(conf_get NODE_SSID 7)"; }
gen_bbscall()   { printf '%s-%s' "$(conf_get CALLSIGN)" "$(conf_get BBS_SSID 4)"; }
gen_chatcall()  { printf '%s-%s' "$(conf_get CALLSIGN)" "$(conf_get CHAT_SSID 12)"; }

# 0.9.147, field (DW1IRF-5): every station was given a BBS's forwarding
# behaviour -- forward on a timer, and send anything new within half a
# minute. On a gateway that is right. On an operator's own station it is
# not: it dials out on its own while the operator is still writing, and a
# message that the CMS refuses is retried over and over through every
# gateway in the script.
#
# What an operator wants from a client station is that mail waits until
# they press Connect now. LinBPQ allows exactly that, and G8BPQ's own
# comment in StartForwarding says so:
#
#     if (ForwardingInfo->Enabled || BBSNumber)  // Menu Command overrides enable
#
# so a manual start still works with Enabled off. The profile the setup
# questions already ask for decides it.
gen_fwd_enabled() {
    case "$(conf_get PROFILE client)" in
        gateway|portable) printf 1 ;;      # carries other stations' mail
        *)                printf 0 ;;      # an operator's own station: manual
    esac
}

# gen_bpq32 > file
gen_bpq32() {
    local profile call node bbs chat loc alias
    profile="$(conf_get PROFILE client)"
    call="$(conf_get CALLSIGN)"
    node="$(gen_nodecall)"; bbs="$(gen_bbscall)"; chat="$(gen_chatcall)"
    loc="$(conf_get LOCATOR)"
    alias="$(conf_get NODE_ALIAS "${call:0:6}")"

    # A client advertises nothing: no node broadcasts, nodes hidden, and a
    # quality of 0 on the radio port so neighbours do not route through it.
    local nodes_interval=0 hidenodes=1 enable_linked=0
    case "$profile" in
        portable|gateway) nodes_interval=60; hidenodes=0 ;;
    esac
    [ "$profile" = "gateway" ] && enable_linked=1

    cat <<CFG
; ============================================================
;  LinBPQ config for a PAREDN station -- GENERATED, do not edit.
;
;  Written by paredn-setup from /etc/paredn/station.conf.
;  Change a setting there and re-run paredn-setup; editing this
;  file by hand means your change is lost next time.
;
;  Station profile: $profile
; ============================================================
NODECALL=$node
NODEALIAS=$alias
LOCATOR=$loc
BBS=1
NODE=1
PASSWORD=$(conf_get NODE_PASSWORD)
LINMAIL
LINCHAT

IDINTERVAL=10
BTINTERVAL=0
PACLEN=236
T3=120
IDLETIME=720

; --- node and routing parameters. LinBPQ has no defaults for these: leave
;     any of them out and it refuses the whole file ("Conversion failed").
OBSINIT=6
OBSMIN=4
NODESINTERVAL=$nodes_interval
L3TIMETOLIVE=25
L4RETRIES=3
L4TIMEOUT=60
L4DELAY=10
L4WINDOW=4
MAXLINKS=64
MAXNODES=250
MAXROUTES=64
MAXCIRCUITS=64
MINQUAL=10
HIDENODES=$hidenodes
ENABLE_LINKED=$enable_linked
FULL_CTEXT=0

; Each block below ends with *** on a line of its own -- that is required.
IDMSG:
$call PAREDN station
***

INFOMSG:
$call -- PAREDN, SARA FM OFDM on VHF.
***

CTEXT:
Welcome to $call. Type ? for help.
***

; --- SARA FM radio port ---
PORT
 PORTNUM=1
 ID=SARA FM
 TYPE=ASYNC
 PROTOCOL=KISS
 IPADDR=127.0.0.1
 TCPPORT=$(conf_get KISS_PORT 8105)
 CHANNEL=A
 QUALITY=$( [ "$profile" = "client" ] && echo 0 || echo 10 )
 MAXFRAME=7
 FULLDUP=0
 FRACK=12000
 RESPTIME=500
 ; 0.9.131: two tries, not five. BPQ's comment character is ';' -- a '#'
 ; here is not a comment, it is a parse error waiting to happen.
 ; On a SARA FM link a connect request takes about 1.5 s and FRACK is 12 s,
 ; so five tries is a minute of calling a station that is not there with the
 ; channel busy throughout. AX25_RETRIES in station.conf changes it.
 RETRIES=$(conf_get AX25_RETRIES 2)
 PACLEN=236
 SLOTTIME=10
 PERSIST=255
 NOKEEPALIVES=1
 KISSOPTIONS=ACKMODE
$( [ "$profile" = "portable" ] && printf ' DIGIFLAG=1\n DIGIPORT=1\n' )
ENDPORT
$(gen_vara_port)
$(gen_packet_ports)

; --- Telnet / web: node pages and BPQ WebMail ---
PORT
 PORTNUM=10
 ID=Telnet Server
 DRIVER=Telnet
 CONFIG
 TCPPORT=8010
 ; 0.9.132: the mail page's live session log is a BPQTermTCP client, and
 ; that handshake is only accepted on the FBB port (DataSocket_ReadFBB in
 ; TelnetV6.c). The telnet port's own login discards anything sent with the
 ; password, so BPQTermTCP is never seen there.
 FBBPORT=$(conf_get NODE_FBB_PORT 8011)
 HTTPPort=$(conf_get BPQ_HTTP_PORT 8080)
 LOCALNET=$(conf_get LOCALNET "127.0.0.1/32")
 LOGINPROMPT=user:
 PASSWORDPROMPT=password:
 MAXSESSIONS=$( [ "$profile" = "client" ] && echo 4 || echo 10 )
 CMS=$(conf_get CMS_ENABLE 1)
 CMSCALL=$call
 CMSPASS=$(conf_get CMS_PASSWORD)
 RELAYAPPL=BBS
 USER=$call,$(conf_get TELNET_PASSWORD),$call,,SYSOP
ENDPORT

APPLICATION 1,BBS,,$bbs
CFG
    # A client has no reason to run a chat server for other people.
    case "$profile" in
        portable|gateway) printf 'APPLICATION 2,CHAT,,%s\n' "$chat" ;;
    esac
}

# 0.9.255: SARA FM's packet ports -- 1200 (Bell 202) and 2400 (UZ7HO
# "AFSK AX.25 2400bd") on KISS TCP, switched on in SARA FM's Packet tab.
# PACKET_ENABLE=0 in station.conf leaves them out. No ACKMODE needed, but
# SARA FM answers it too. Ports 3 and 4: ATT 3 then C CALL for 1200.
gen_packet_ports() {
    [ "$(conf_get PACKET_ENABLE 1)" = "1" ] || return 0
    cat <<PKT

; --- Packet 1200 and 2400: SARA FM's Packet tab (in place of UZ7HO) ---
PORT
 PORTNUM=3
 ID=Packet 1200 (SARA FM)
 TYPE=ASYNC
 PROTOCOL=KISS
 IPADDR=127.0.0.1
 TCPPORT=$(conf_get PACKET_1200_PORT 8101)
 CHANNEL=A
 QUALITY=0
 MAXFRAME=4
 FULLDUP=0
 FRACK=7000
 RESPTIME=1500
 RETRIES=10
 PACLEN=128
 SLOTTIME=100
 PERSIST=63
ENDPORT

PORT
 PORTNUM=4
 ID=Packet 2400 (SARA FM)
 TYPE=ASYNC
 PROTOCOL=KISS
 IPADDR=127.0.0.1
 TCPPORT=$(conf_get PACKET_2400_PORT 8102)
 CHANNEL=A
 QUALITY=0
 MAXFRAME=4
 FULLDUP=0
 FRACK=5000
 RESPTIME=1000
 RETRIES=10
 PACLEN=236
 SLOTTIME=100
 PERSIST=63
ENDPORT
PKT
}

# 0.9.225: LinBPQ's VARA FM port -- SARA FM's VARA port, where Auto runs
# PAREDN's VerityRF for each call LinBPQ makes (on call), so Webmail reaches the
# VARA FM gateways too. Only once VerityRF is built (pi/build_verityrf_pi.sh),
# or when station.conf says VARA_ENABLE=1; VARA_ENABLE=0 leaves it out.
# LinBPQ stays connected to it; SARA FM answers until a call is made.
gen_vara_port() {
    local want
    want="$(conf_get VARA_ENABLE auto)"
    if [ "$want" = "auto" ]; then
        [ -x "$(conf_get SARA_DIR "$HOME/sara-fm")/verityrf/verityrf" ] && want=1 || want=0
    fi
    [ "$want" = "1" ] || return 0
    cat <<VARA

; --- VARA FM: SARA FM's VARA port (Auto starts VerityRF for each call) ---
PORT
 PORTNUM=2
 ID=VARA FM (VerityRF)
 DRIVER=VARA
 CONFIG
 ADDR 127.0.0.1 $(conf_get VARA_PORT 8300)
ENDPORT
VARA
}

# gen_webmail_config > file
gen_webmail_config() {
    printf 'BPQ32_IP=%s\n'              "$(conf_get BPQ_HOST 127.0.0.1)"
    printf 'BPQ32_PORT=%s\n'            "$(conf_get BPQ_HTTP_PORT 8080)"
    printf 'PROXY_PORT=%s\n'            "$(conf_get WEBMAIL_PORT 3000)"
    printf 'FORWARD_PARTNERS=%s\n'      "$(conf_get FORWARD_PARTNERS '')"
    printf 'BPQ32_MAX_CONNECTIONS=%s\n' "$(conf_get BPQ_MAX_CONNECTIONS 2)"
    printf 'SARA_FM_URL=http://%s:%s\n' "$(conf_get BPQ_HOST 127.0.0.1)" "$(conf_get SARA_WEB_PORT 8090)"
    # 0.9.131: where LinBPQ keeps its logs, so the mail page can show the
    # forwarding conversation live while a gateway session runs.
    printf 'LINBPQ_DIR=%s\n'            "$(conf_get LINBPQ_DIR "$HOME/linbpq")"
}

# Write a file, keeping one backup of what was there before. Never leaves a
# half-written config behind if something goes wrong mid-write.
gen_write() {
    local path="$1" tmp
    tmp="$(mktemp)" || return 1
    cat > "$tmp" || { rm -f "$tmp"; return 1; }
    if [ -s "$tmp" ]; then
        [ -f "$path" ] && cp -p "$path" "$path.bak" 2>/dev/null
        cat "$tmp" > "$path" || { rm -f "$tmp"; return 1; }
        rm -f "$tmp"
        chmod 600 "$path" 2>/dev/null || true   # it carries passwords
        return 0
    fi
    rm -f "$tmp"; return 1
}

# ---------------------------------------------------------------- linmail.cfg
#
# LinBPQ's mail settings: the operator's own user record and the forwarding
# entries. Without these a station looks configured and silently cannot send
# email -- the boxes live in Mail Management and a volunteer has no way to
# guess which ones matter.
#
# This is only ever written when there is NO linmail.cfg, because LinBPQ owns
# the file: it rewrites it from memory as it runs, so anything written under a
# running node is lost, and anything a volunteer later sets by hand would be
# destroyed by regenerating it. A fresh station gets a working file; an
# existing one is never touched.
#
# The user record is a caret-separated string:
#   Name^QTH^HomeBBS^^Password^^CMSPass^0^FLAGS^0^n^1^0^0^counters^counters
# The flags are copied from a known-good station rather than reconstructed:
#   86032  the station's own operator -- BBS, Permit Email, RMS Express User,
#          Poll RMS, Allow Sending Bulls
#   262160 a plain BBS partner -- BBS only
# 0.9.131: + F_Expert (0x4). Decoded from a generated file the way LinBPQ
# parses it: 86032 = F_BBS | F_EMAIL | F_POLLRMS | F_Temp_B2_BBS, with Expert
# missing, so the operator met the beginner prompts on their own node.
# 0.9.133: the operator record no longer claims to be a BBS or to own a BBS
# number. This is tidiness, NOT a fix -- LinBPQ forces the BBS bit onto the
# record named BBSName at every start (LinBPQ.c ~1688, "Make sure there is a
# user record for the BBS, with BBS bit set"), so the station still appears
# in its own forwarding list and a message addressed to the operator still
# logs "Matches BBS <call>". Writing the flag ourselves only duplicated what
# BPQ does anyway, and said something about intent that was not true.
#
#   F_Expert  0x0004   no beginner prompts
#   F_SYSOP   0x0008   the operator runs this station
#   F_EMAIL   0x1000   may use internet addresses
#   F_POLLRMS 0x4000   their mail is collected from the RMS
# = 0x500C = 20492.
PAREDN_FLAGS_OPERATOR=20492
# 0.9.120: a partner is F_BBS and nothing else (16). It used to be 262160,
# which is F_BBS plus F_NOBULLS -- and F_NOBULLS on a record refuses an SB
# command from that station (BBSUtilities.c). BBS forwarding sends bulletins
# with SB, so a partner carrying that flag could not forward a bulletin to
# us. It was never written to a config, so nothing in the field has it.
# 0.9.131: 16 was F_BBS alone -- enough to keep the forwarding entry, and
# nothing else. A partner record now carries what a forwarding partner needs:
#   F_BBS          0x00010  it is a BBS, so the entry survives the load
#   F_Expert       0x00004  no beginner prompts in a forwarding session
#   F_EMAIL        0x01000  may carry email addresses
#   F_Temp_B2_BBS  0x10000  B2 protocol partner ("RMS Express" in the web UI)
# = 0x11014 = 69652.
PAREDN_FLAGS_BBS_PARTNER=69652

_lm_counters=',,,,,,,,,,,,,,,,,,,,,,,,,'

# gen_linmail > file
gen_linmail() {
    local call ha name qth home
    call="$(conf_get CALLSIGN)"
    ha="$(conf_get HROUTE 'NCR.LUZ.PHL.ASIA')"
    name="$(conf_get OPERATOR_NAME "$call")"
    qth="$(conf_get QTH '')"
    home="$(conf_get HOME_BBS "")"
    [ -n "$home" ] || home="$call.$ha"

    cat <<LM
main :
{
  // 0.9.130: EVERY one of these has to be written, because LinBPQ's
  // GetIntValue returns 0 for a key that is not in the file and only MaxAge
  // is guarded against that. A missing MaxRXSize therefore means "reject
  // every message larger than zero bytes" -- which is what every station
  // this installer built was doing to its incoming mail.
  //
  // Found on DW1IRF-5, in LinBPQ's own BBS log, after the radio, the
  // gateway and the forwarding settings had all been cleared of blame:
  //     <RMS  ;PM: K6IRF ... TEST EMAIL MESSAGE A
  //     <RMS  FC EM 5NYZVFKO3BOE 252 196 0
  //     ?RMS  Message Rejected by Size Limit
  //     >RMS  FS --
  // The mail was offered and the station said no, twice, politely.
  MaxRXSize = $(conf_get MAX_MSG_BYTES 200000);
  MaxTXSize = $(conf_get MAX_MSG_BYTES 200000);
  MaxAge = 60;
  BidLifetime = 60;
  UserLifetime = 180;
  LogLifetime = 30;
  MaxMsgno = 0;
  Streams = 10;
  BBSApplNum = 1;
  BBSName = "$call";
  SYSOPCall = "$call";
  H-Route = "#$ha";
  AMPRDomain = "";
  EnableUI = 0;
  RefuseBulls = 0;
  OnlyKnown = 1;
  reportMailEvents = 0;
  // 0.9.133: BOTH of these must be on for a PAREDN station, because the
  // station's BBS name IS the operator's callsign.
  //
  // Field (DW1IRF-5): a message from DW1IRF to K6IRF came down from the CMS
  // intact -- FS Y, CRC checked, stored as Msg 22 -- and then sat in the
  // message base addressed to the BBS instead of to the operator, who
  // therefore never saw it. BPQ re-addresses such a message only when this
  // is set (BBSUtilities.c ~11681):
  //
  //     if (SendBBStoSYSOPCall)
  //         if (_stricmp(FullTo, BBSName) == 0)
  //             strcpy(Msg->to, SYSOPCall);
  //
  // We were writing 0 here, so every message addressed to the station's own
  // callsign -- which is how anyone would address mail to this operator --
  // arrived and then went nowhere.
  SendSYStoSYSOPCall = $(conf_get SYS_MSGS_TO_SYSOP 1);
  SendBBStoSYSOPCall = $(conf_get BBS_MSGS_TO_SYSOP 1);
  DontHoldNewUsers = 1;
  DefaultNoWINLINK = 0;
  AllowAnon = 0;
  DontNeedHomeBBS = 0;
  DontCheckFromCall = 1;
  UserCantKillT = 0;
  ForwardToMe = 0;
  SMTPPort = 0;
  POP3Port = 0;
  NNTPPort = 0;
  RemoteEmail = 0;
  SendAMPRDirect = 0;
  MailForInterval = 0;
  MailForText = "";
  AuthenticateSMTP = 0;
  MulticastRX = 0;
  SMTPGatewayEnabled = 0;
  Log_BBS = 1;
  Log_TCP = 1;
  WelcomeMsg = "Hello \$I. Latest Message is \$L, Last listed is \$Z\\r\\n";
  NewUserWelcomeMsg = "Hello \$I. Latest Message is \$L, Last listed is \$Z\\r\\n";
  Prompt = "de $call>\\r\\n";
  NewUserPrompt = "de $call>\\r\\n";
};
BBSForwarding :
{
$(gen_linmail_partners fwd)
$(gen_linmail_rms)
};
BBSUsers :
{
  // field 11 is BBSNumber, and only a BBS has one. Leaving it at 1 made
  // LinBPQ list the operator among the forwarding partners -- a station
  // forwarding to itself. Partners keep their numbers from 2 up.
  // (linmail.cfg is libconfig: comments are // or #, never ';'.)
  $call = "$name^$qth^$home^^$(conf_get TELNET_PASSWORD)^^$(conf_get CMS_PASSWORD)^0^$PAREDN_FLAGS_OPERATOR^0^0^1^0^0^$_lm_counters^$_lm_counters";
$(gen_linmail_partners users)$(gen_linmail_rms_user)
};
LM
}

# 0.9.120: the RMS entry needs a user record of its own, or LinBPQ drops it.
#
# Found on a real node: a generated linmail.cfg whose BBSForwarding held a
# correct RMS entry came back from LinBPQ with that entry simply absent --
# Mail Mgmt > Forwarding listed the BBS partners and not RMS. LinBPQ keeps a
# forwarding entry only while a user record of the same name exists and is
# marked as a BBS. So every station built from 0.9.118 or 0.9.119 had an RMS
# entry that was never loaded, and no way for email to leave by radio until
# someone added that record by hand.
#
# Its BBS number follows the partners': the operator is 1, partners 2..n+1,
# RMS last. Two records sharing a number is the other way an entry vanishes.
gen_linmail_rms_user() {
    [ -n "$(conf_get RMS_GATEWAYS '')" ] || return 0
    local n; n=$(( $(gen_linmail_partner_count) + 2 ))
    # 0.9.131: field 7 is CMSPass. For the ;PR: login BPQ tries this record's
    # CMSPass first, then its plain password, and only then looks up the
    # connecting callsign (BBSUtilities.c ~8865). Leaving it empty worked by
    # that last fallback alone.
    printf '\n  RMS = "RMS Gateway^^^^^^%s^0^%s^0^%s^1^0^0^%s^%s";' \
        "$(conf_get CMS_PASSWORD '')" "$PAREDN_FLAGS_BBS_PARTNER" "$n" \
        "$_lm_counters" "$_lm_counters"
}

# Only the home BBS is polled when idle. Calling every partner on a timer
# would put a client station on the air six times an hour for mail that its
# home BBS already holds.
gen_is_home_bbs() {
    local call="$1" home
    home="$(conf_get HOME_BBS '' | cut -d. -f1 | tr '[:lower:]' '[:upper:]')"
    [ -n "$home" ] && [ "$(printf '%s' "$call" | tr '[:lower:]' '[:upper:]')" = "$home" ]
}

# 0.9.184: which ONE partner carries the area routing (ATCalls / HRoutes).
#
# The home BBS when it is in the partner list, and the first partner when it
# is not. Never none: a station with no partner claiming its area has nowhere
# to queue packet mail for other stations, and that failure is silent -- the
# message is written, accepted, and simply never leaves.
#
# Printed as a bare uppercase base callsign so it can be compared with the
# calls the partner loop has already stripped of their SSIDs.
gen_routing_partner() {
    local list item call home first=""
    list="$(conf_get FORWARD_PARTNERS '')"
    [ -n "$list" ] || return 0
    home="$(conf_get HOME_BBS '' | cut -d. -f1 | cut -d- -f1 | tr '[:lower:]' '[:upper:]')"
    local IFS=,
    for item in $list; do
        call="${item%%:*}"
        call="$(printf '%s' "$call" | tr -d '[:space:]' | tr 'a-z' 'A-Z')"
        case "$call" in RMS*|'') continue ;; esac
        call="${call%%-*}"
        [ "$call" = "$(conf_get CALLSIGN)" ] && continue
        [ -n "$home" ] && [ "$call" = "$home" ] && { printf '%s' "$call"; return 0; }
        [ -z "$first" ] && first="$call"
    done
    printf '%s' "$first"
}

gen_linmail_partner_count() {
    gen_linmail_partners users | grep -c '^  [A-Z0-9]* = ' || true
}

# 0.9.120: the BBS partners, as entries the node can actually call.
#
# FORWARD_PARTNERS used to go only to the webmail, as the labels on its
# Connect now buttons -- so a volunteer answered "DV1UK-4:Packet mail" in
# setup, and then found the node had no forwarding entry for DV1UK and could
# not call it. Each partner now gets both halves: a user record marking it a
# BBS, and a forwarding entry with a connect script for its SSID.
#
# The area routing -- ATCalls and HRoutes -- goes on the HOME BBS ONLY.
#
# 0.9.184, field (DW1IRF-5): every partner used to carry the area from this
# station's H-route (NCR.LUZ.PHL.ASIA -> PHL) in ATCalls, and "$area.ASIA" in
# HRoutes. On a station with four partners that means four entries each
# saying "I will carry anything bound for the Philippines" -- so one bulletin
# to ALL@PHL was queued four times and went on the air four times. He found
# it as "4 duplicate mails... like the PI station is running like a BBS and
# not a standalone client station", which is exactly what it was.
#
# That is correct for a BBS, which is choosing between neighbours it can
# relay through. A client has one uplink: its home BBS, which routes onward.
# Everyone else keeps TOCalls, so mail addressed to that station specifically
# still forwards straight there, and claims nothing else.
#
# Both fields matter and they catch different mail. ATCalls is the "@BBS" a
# bulletin is addressed to (ALL@PHL); HRoutes is the hierarchical route of a
# personal address (k9abc@dx1prd.ncr.luz.phl.asia). Blanking one and leaving
# the other moves the duplication rather than stopping it.
#
# If no partner matches HOME_BBS -- it was left blank, or names a station not
# in the list -- the FIRST partner takes the routing. Something has to, or
# packet mail to other stations is queued nowhere at all and sits in the
# mailbox looking sent.
#
# RMS entries in the list are skipped: gen_linmail_rms writes that one.
gen_linmail_partners() {
    local what="$1" list item call ssid area n=1
    list="$(conf_get FORWARD_PARTNERS '')"
    [ -n "$list" ] || return 0
    area="$(conf_get HROUTE 'NCR.LUZ.PHL.ASIA' | awk -F. '{print $(NF-1)}')"
    local route_call; route_call="$(gen_routing_partner)"

    local IFS=,
    for item in $list; do
        call="${item%%:*}"                     # drop the ":label", which may hold spaces
        call="$(printf '%s' "$call" | tr -d '[:space:]')"
        call="$(printf '%s' "$call" | tr 'a-z' 'A-Z')"
        case "$call" in RMS*|'') continue ;; esac
        ssid="${call#*-}"; [ "$ssid" = "$call" ] && ssid=4
        call="${call%%-*}"
        [ "$call" = "$(conf_get CALLSIGN)" ] && continue     # not ourselves
        n=$((n + 1))                           # 1 is the operator's own record
        if [ "$what" = users ]; then
            printf '  %s = "%s BBS^^%s.%s^^^^^0^%s^0^%s^1^0^0^%s^%s";\n' \
                "$call" "$call" "$call" "$area" "$PAREDN_FLAGS_BBS_PARTNER" \
                "$n" "$_lm_counters" "$_lm_counters"
        else
            cat <<PARTNER
  $call :
  {
    TOCalls = "$call";
    ConnectScript = "C 1 $call-$ssid";
    ATCalls = "$([ "$call" = "$route_call" ] && printf '%s' "$area")";
    HRoutes = "$([ "$call" = "$route_call" ] && printf '%s.ASIA' "$area")";
    HRoutesP = "$([ "$call" = "$route_call" ] && conf_get HROUTE 'NCR.LUZ.PHL.ASIA')";
    FWDTimes = "";
    Enabled = $(gen_fwd_enabled);
    RequestReverse = $(gen_is_home_bbs "$call" && echo 1 || echo 0);
    AllowBlocked = 1;
    AllowCompressed = 1;
    UseB1Protocol = 1;
    UseB2Protocol = 0;
    SendCTRLZ = 0;
    FWDPersonalsOnly = 0;
    FWDNewImmediately = 1;
    FwdInterval = 600;
    RevFWDInterval = $(gen_is_home_bbs "$call" && echo $(( $(conf_get BBS_POLL_MINUTES 60) * 60 )) || echo 0);
    MaxFBBBlock = 10000;
    ConTimeout = 120;
    BBSHA = "$call.$(conf_get HROUTE 'NCR.LUZ.PHL.ASIA')";
  };
PARTNER
        fi
    done
}

# The RMS entry: how email leaves by radio. Its connect script tries each
# gateway in turn, waiting five seconds before the next -- the pattern a
# working station uses. B2 on, no BBSHA: an RMS gateway is not a BBS.
# 0.9.129: a station has to CALL the gateway to be given its email.
#
# Found on DW1IRF-5: mail sent from the station went out fine, and mail sent
# TO the station never arrived. FWDNewImmediately = 1 dials when something is
# queued, so sending worked; with RequestReverse = 0 and RevFWDInterval = 0
# nothing ever dialled when the queue was empty, so waiting email sat at the
# CMS indefinitely. A client station's mail is mostly inbound, which made
# this the wrong way round.
#
# RevFWDInterval is in SECONDS: LinBPQ compares it against time(NULL)
# (BBSUtilities.c ~9489). "30" there would call every thirty seconds and sit
# on the channel, so the setting is asked for in minutes and converted here.
gen_linmail_rms() {
    local gw script first=1 g
    gw="$(conf_get RMS_GATEWAYS "")"
    [ -n "$gw" ] || return 0
    local _rms_rev=1 _rms_rev_secs
    _rms_rev_secs=$(( $(conf_get RMS_POLL_MINUTES 30) * 60 ))
    if [ "$_rms_rev_secs" -le 0 ]; then _rms_rev=0; _rms_rev_secs=0; fi
    script=""
    for g in $(printf '%s' "$gw" | tr ',' ' '); do
        g="$(printf '%s' "$g" | tr -d '[:space:]' | tr 'a-z' 'A-Z')"
        # 0.9.225: "VARA:4I1JKA-10" is a VARA FM gateway, called on LinBPQ's
        # VARA port (2, see gen_vara_port); a plain callsign is SARA FM (1).
        local port=1
        case "$g" in VARA:*) port=2; g="${g#VARA:}" ;; esac
        # 0.9.134, field (DW1IRF-5): a script ending "ELSE PAUSE 5 C 1 RMS".
        # RMS is the name of the ENTRY, not of a station: there is nothing on
        # the air called RMS, so that line is a connect attempt that can only
        # fail, and being last it is what the cycle ends on. A gateway is
        # always a callsign with an SSID, so anything else is dropped here
        # rather than written into a script the operator then has to find.
        case "$g" in
            ''|RMS|CMS|TELNET) continue ;;
            *-[0-9]|*-[0-9][0-9]) : ;;
            *) continue ;;
        esac
        # 0.9.233 (DW1IRF): a VARA port is ATTACHed, then the call is a plain
        # "C CALL" -- "C 2 CALL" is refused by LinBPQ for a VARA port, and the
        # script's ELSE then dialled the next gateway on SARA FM instead.
        local dial="C $port $g"
        [ "$port" = 2 ] && dial="ATT 2\\r\\nC $g"
        if [ "$first" = 1 ]; then script="$dial"; first=0
        else script="$script\\r\\nELSE\\r\\nPAUSE 5\\r\\n$dial"; fi
    done
    # Every answer was dropped: an entry with an empty script dials nothing,
    # so write no entry at all rather than a broken one.
    [ -n "$script" ] || return 0
    cat <<RMS
  RMS :
  {
    TOCalls = "RMS";
    ConnectScript = "$script";
    ATCalls = "";
    HRoutes = "";
    HRoutesP = "";
    FWDTimes = "";
    Enabled = $(gen_fwd_enabled);
    RequestReverse = $_rms_rev;
    AllowBlocked = 1;
    AllowCompressed = 1;
    UseB1Protocol = 1;
    UseB2Protocol = 1;
    SendCTRLZ = 0;
    FWDPersonalsOnly = 0;
    FWDNewImmediately = 1;
    FwdInterval = 30;
    RevFWDInterval = $_rms_rev_secs;
    MaxFBBBlock = 10000;
    ConTimeout = 120;
    BBSHA = "";
  };
RMS
}
