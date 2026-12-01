#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (c) 2026 PAREDN / DW1IRF
#
# install_linbpq.sh -- add LinBPQ (G8BPQ's node + BBS, the Linux BPQ32) to a
# SARA FM Raspberry Pi, for a go-kit or small gateway:
#
#     bash pi/install_linbpq.sh  YOURCALL
#
# - downloads LinBPQ for the Pi into ~/linbpq (G8BPQ's 32-bit build; on 64-bit
#   Raspberry Pi OS it installs the 32-bit libraries it needs)
# - writes a starter ~/linbpq/bpq32.cfg ONLY if there is none: node, BBS,
#   web pages on port 8080, and the SARA FM radio port (KISS TCP 8105,
#   ACKMODE) -- passwords left as CHANGEME for you to fill in
# - sets LinBPQ to start at boot after SARA FM (service 'linbpq')
#
# LinBPQ is G8BPQ's software with its own terms; this script only fetches it
# from his site. Then install PAREDN Webmail (its linux/install.sh) for the
# phone mail page.
set -euo pipefail
CALL="$(echo "${1:-}" | tr '[:lower:]' '[:upper:]')"
[ -n "$CALL" ] || { echo "usage: bash pi/install_linbpq.sh YOURCALL"; exit 1; }
USER_NAME="${SUDO_USER:-$USER}"
HOME_DIR="$(getent passwd "$USER_NAME" | cut -d: -f6)"
BPQ="$HOME_DIR/linbpq"
# where this copy of SARA FM lives, for the closing instructions
SARA_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SITE="www.cantab.net/users/john.wiseman/Downloads"

echo "== LinBPQ for $CALL in $BPQ"
mkdir -p "$BPQ/HTML"
cd "$BPQ"

# v0.9.119: which machine is this? The Pi is not the only station any more --
# a Dell Wyse 3040 and other small x86 boxes make good go-kits, and G8BPQ
# builds for both. They need different downloads and different libraries.
MACH="$(uname -m)"
case "$MACH" in
  aarch64|armv7l|armv6l) BPQ_BUILD="pilinbpq"; PLATFORM="Raspberry Pi / ARM" ;;
  x86_64)                BPQ_BUILD="linbpq64"; PLATFORM="64-bit PC (x86_64)" ;;
  i686|i386)             BPQ_BUILD="linbpq";   PLATFORM="32-bit PC (i386)" ;;
  *)                     BPQ_BUILD="";         PLATFORM="$MACH (unknown)" ;;
esac
echo "   machine: $PLATFORM"

echo "== 1/5 Libraries"
sudo apt-get update
sudo apt-get install -y unzip curl binutils
# Each entry below lists the package names this library has gone by: Debian
# renamed several of them in the 64-bit time_t change (libasound2 ->
# libasound2t64 in Trixie), so try each name and take the first that installs.
LIBSETS="libc6 zlib1g libpcap0.8|libpcap0.8t64 libasound2|libasound2t64 libminiupnpc17|libminiupnpc18|libminiupnpc16 libconfig9|libconfig11"
if [ "$MACH" = "aarch64" ]; then
  # G8BPQ's Pi build is 32-bit (armhf): add the 32-bit libraries it uses
  sudo dpkg --add-architecture armhf
  sudo apt-get update
  SUF=":armhf"
else
  SUF=""
  LIBSETS="${LIBSETS#libc6 }"
fi
for set in $LIBSETS; do
  ok=""
  for name in $(echo "$set" | tr '|' ' '); do
    if sudo apt-get install -y "${name}${SUF}" >/dev/null 2>&1; then ok="$name"; break; fi
  done
  if [ -n "$ok" ]; then
    echo "   [OK] $ok${SUF}"
  else
    echo "   [WARN] none of these installed: $(echo "$set" | tr '|' ' ') ${SUF:+($SUF)}"
    echo "          step 5 will say whether LinBPQ actually needs it"
  fi
done

# Build LinBPQ from G8BPQ's source. Used when there is no binary for this
# machine, or the one there is will not run on it.
#
# Two things trip this up on a current Debian or Ubuntu, both found the hard
# way building 6.0.26.1 on x86_64:
#
#   1. G8BPQ's instructions name libbacktrace-dev, which no longer exists in
#      Debian or Ubuntu. GCC ships libbacktrace.a inside its own directory, so
#      the build is pointed at that.
#   2. The 'nomqtt' target still links -lbacktrace, so (1) is needed even when
#      building without MQTT. The MQTT library is dropped anyway: a station
#      does not need it and it is one less package on a small disk.
#
# The binary comes out around 5.5 MB with debug symbols; it is stripped to
# about a quarter of that, which matters on an 8 GB eMMC.
build_linbpq_from_source() {
    local src="$BPQ/src" gccdir strip_before strip_after free_kb
    echo "   == building LinBPQ from source (15-25 minutes on a slow machine)"

    free_kb="$(df -Pk "$BPQ" | awk 'NR==2{print $4}')"
    if [ "${free_kb:-0}" -lt 2000000 ]; then
        echo "   [ERROR] less than 2 GB free on $BPQ -- the build tools alone need about 500 MB."
        echo "           Free some space, or put a built linbpq here yourself."
        return 1
    fi

    sudo apt-get install -y git build-essential libminiupnpc-dev libconfig-dev \
        libpcap-dev zlib1g-dev libcap2-bin libjansson-dev || return 1

    rm -rf "$src"
    git clone --depth 1 https://github.com/g8bpq/linbpq.git "$src" || return 1

    gccdir="$(dirname "$(find /usr/lib/gcc -name libbacktrace.a 2>/dev/null | head -1)")"
    if [ ! -d "$gccdir" ]; then
        echo "   [ERROR] no libbacktrace.a on this system and no package provides it."
        return 1
    fi
    echo "   using libbacktrace from $gccdir"

    ( cd "$src" && make nomqtt \
        LIBS="-lminiupnpc -lm -lz -lpthread -lconfig -lpcap -L$gccdir -lbacktrace" ) || return 1
    [ -x "$src/linbpq" ] || return 1

    strip_before="$(stat -c %s "$src/linbpq")"
    strip "$src/linbpq" 2>/dev/null || true
    strip_after="$(stat -c %s "$src/linbpq")"
    cp "$src/linbpq" "$BPQ/linbpq" && chmod +x "$BPQ/linbpq"
    echo "   stripped $((strip_before / 1024)) KB -> $((strip_after / 1024)) KB"

    bpq_runs linbpq || { echo "   [ERROR] the built linbpq will not run"; return 1; }

    # The build tree is 300 MB of object files and is not needed again.
    rm -rf "$src"
    echo "   [note] the build tools are still installed. On a small disk, reclaim"
    echo "          about 500 MB with:  sudo apt-get purge -y build-essential && sudo apt-get autoremove -y"
    return 0
}

echo "== 2/5 LinBPQ program and web pages"
fetch() { curl -fsSL -o "$2" "https://$SITE/$1" || curl -fsSL -o "$2" "http://$SITE/$1"; }
# Does a downloaded file actually run on this machine? A binary for the wrong
# architecture downloads perfectly happily and then fails with "cannot execute
# binary file", or nothing at all.
bpq_runs() {
    [ -s "$1" ] || return 1
    chmod +x "$1" 2>/dev/null
    "./$1" -v >/dev/null 2>&1
}

got_linbpq=""
if [ -n "$BPQ_BUILD" ]; then
    # The Pi build lives under Beta/; the PC builds sit in the Downloads root.
    for path in "Beta/$BPQ_BUILD" "$BPQ_BUILD"; do
        if fetch "$path" linbpq.new && bpq_runs linbpq.new; then
            mv linbpq.new linbpq && chmod +x linbpq
            got_linbpq="$path"; break
        fi
        rm -f linbpq.new
    done
fi

if [ -n "$got_linbpq" ]; then
    echo "   [OK] linbpq downloaded ($got_linbpq) and it runs here"
elif [ -x linbpq ] && bpq_runs linbpq; then
    echo "   [WARN] download failed -- keeping the working linbpq already here"
else
    # Nothing to download, or what came down will not run on this machine.
    # Building from source is the way out, and on x86_64 it works: verified
    # against LinBPQ 6.0.26.1. It costs about 500 MB of build tools and
    # 15-25 minutes on a slow machine, so it is offered, not assumed.
    echo "   [!!] no LinBPQ binary for $PLATFORM could be downloaded and run."
    if [ "${BUILD_FROM_SOURCE:-}" = "1" ] || {
            [ -t 0 ] && read -r -p "   Build it from source instead? [y/N]: " a && case "$a" in [Yy]*) true ;; *) false ;; esac
       }; then
        if build_linbpq_from_source; then
            echo "   [OK] linbpq built from source"
        else
            echo "   [ERROR] the build failed -- see the messages above."
            exit 1
        fi
    else
        echo "           Either re-run with BUILD_FROM_SOURCE=1, or fetch the right build"
        echo "           for this machine from G8BPQ's site yourself, save it as $BPQ/linbpq"
        echo "           and run 'chmod +x $BPQ/linbpq', then run this script again."
        exit 1
    fi
fi
if fetch HTMLPages.zip HTMLPages.zip; then
  unzip -oq HTMLPages.zip -d HTML && rm -f HTMLPages.zip && echo "   [OK] web pages in $BPQ/HTML"
else
  echo "   [WARN] HTMLPages.zip not downloaded -- the node's own management pages may be missing"
fi

echo "== 3/5 bpq32.cfg"
if [ -f bpq32.cfg ]; then
  echo "   [OK] keeping your existing bpq32.cfg"
else
  cat > bpq32.cfg <<CFG
; ============================================================
;  LinBPQ starter config for a SARA FM go-kit / small station
;  Written by SARA FM's pi/install_linbpq.sh. Same format as
;  BPQ32.cfg on Windows. Fill in every CHANGEME, then:
;      sudo systemctl restart linbpq
; ============================================================
NODECALL=$CALL-2
NODEALIAS=CHANGE          ; up to 6 characters
LOCATOR=CHANGEME          ; your grid square, e.g. PK04lo
BBS=1
NODE=1
PASSWORD=CHANGEME         ; sysop password for the node
; start the BBS (mail) and chat with the node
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
NODESINTERVAL=60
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
HIDENODES=0
ENABLE_LINKED=0
FULL_CTEXT=0

; Each block below ends with *** on a line of its own -- that is required.
IDMSG:
$CALL SARA FM node
***

INFOMSG:
SARA FM OFDM node, PAREDN.
***

CTEXT:
Welcome to the $CALL node. Type ? for help.
***

; --- SARA FM radio port: see BPQ32.cfg.example in the SARA FM folder ---
PORT
 PORTNUM=1
 ID=SARA FM
 TYPE=ASYNC
 PROTOCOL=KISS
 IPADDR=127.0.0.1
 TCPPORT=8105             ; = SARA FM's "KISS TCP port"
 CHANNEL=A
 QUALITY=0
 MAXFRAME=7
 FULLDUP=0
 FRACK=12000
 RESPTIME=500
 RETRIES=5
 PACLEN=236
 SLOTTIME=10
 PERSIST=255
 NOKEEPALIVES=1
 KISSOPTIONS=ACKMODE
ENDPORT

; --- Telnet / web: node web pages and BPQ WebMail on HTTPPort ---
PORT
 PORTNUM=10
 ID=Telnet Server
 DRIVER=Telnet
 CONFIG
 TCPPORT=8010
 FBBPORT=8011
 HTTPPort=8080            ; PAREDN Webmail talks to this port
 LOCALNET=127.0.0.1/32,100.64.0.0/10
 LOGINPROMPT=user:
 PASSWORDPROMPT=password:
 MAXSESSIONS=10
 CMS=1                    ; send mail to Winlink over the internet when there is internet
 CMSCALL=$CALL
 CMSPASS=CHANGEME         ; your Winlink password
 RELAYAPPL=BBS
 USER=$CALL,CHANGEME,$CALL,,SYSOP
ENDPORT

APPLICATION 1,BBS,,$CALL-4
APPLICATION 2,CHAT,,$CALL-12
CFG
  echo "   [OK] wrote a starter bpq32.cfg -- edit the CHANGEME lines"
fi

echo "== 3b/5 Winlink form directories"
# Without these, LinBPQ 6.0.26.1 logs "cant open forms dir" and then dies with
# SIGSEGV in DisplayWebForm (WebMail.c:3576) the moment anyone opens a message
# carrying a Winlink form -- taking the node off the air until it restarts.
# Found at DW1IRF-5, 2026-11-12. BPQ32 on Windows finds the templates Winlink
# Express installs, which is why it never showed there.
mkdir -p "$BPQ/Standard_Templates" "$BPQ/Local_Templates"
echo "   [OK] $BPQ/Standard_Templates and Local_Templates"
for d in "$HOME_DIR/paredn-webmail/app/Templates" "$HOME_DIR/webmail/app/Templates"; do
  if [ -d "$d" ]; then
    cp -r "$d/." "$BPQ/Standard_Templates/" 2>/dev/null && \
      echo "   [OK] copied the Winlink forms from $d"
    break
  fi
done
if [ -z "$(ls -A "$BPQ/Standard_Templates" 2>/dev/null)" ]; then
  echo "   [NOTE] no form templates found to copy. The directories alone stop"
  echo "          the crash, but a form will not render until its template is"
  echo "          in $BPQ/Standard_Templates -- copy them from PAREDN Webmail's"
  echo "          app/Templates folder, or from Winlink Express on a PC."
fi

echo "== 4/5 Start at boot (service 'linbpq', after SARA FM)"
sudo tee /etc/systemd/system/linbpq.service >/dev/null <<UNIT
[Unit]
Description=LinBPQ node and BBS
After=network-online.target sara-fm.service
Wants=network-online.target
# LinBPQ 6.0.26.1 can crash in ProcessHTTPMessage on some mail pages (seen
# at DW1IRF-5 opening a message with Winlink form attachments). Without
# this, a run of crashes makes systemd stop restarting it for minutes and
# the station is off the air with no one at the keyboard.
StartLimitIntervalSec=0

[Service]
User=$USER_NAME
WorkingDirectory=$BPQ
# SARA FM must be listening on its KISS port first. Short, because this also
# runs after a crash, and LinBPQ retries the KISS port on its own anyway --
# a long wait here only lengthens an outage.
ExecStartPre=/bin/sleep 3
ExecStart=$BPQ/linbpq
Restart=always
RestartSec=3
# so a missing library or a config error lands in journalctl -u linbpq
StandardOutput=journal
StandardError=journal
SyslogIdentifier=linbpq

[Install]
WantedBy=multi-user.target
UNIT
sudo systemctl daemon-reload
sudo systemctl enable linbpq.service

# 0.9.136: say plainly what is still running. Unlike the modem, the node is
# NOT restarted here -- a restart drops every station connected to it and
# interrupts a forwarding session in progress, which is not a decision an
# installer should make on a live node. But an operator who is not told
# will reasonably think the new binary is in use when it is not.
if systemctl is-active --quiet linbpq.service; then
    echo "   The node is running and has NOT been restarted: that would drop"
    echo "   anyone connected and interrupt a forwarding session. It keeps"
    echo "   running the old binary until you restart it yourself, when the"
    echo "   node is quiet:"
    echo "       sudo systemctl restart linbpq"
fi

echo "== 5/5 Check LinBPQ can actually run"
# ldd cannot read a 32-bit binary on a 64-bit Pi, so ask the binary itself
# which libraries it needs and look for each one by hand.
MISSING=""
if command -v objdump >/dev/null 2>&1; then
  for so in $(objdump -p "$BPQ/linbpq" 2>/dev/null | awk '/NEEDED/{print $2}'); do
    found=""
    for d in /lib/arm-linux-gnueabihf /usr/lib/arm-linux-gnueabihf \
             /lib/aarch64-linux-gnu /usr/lib/aarch64-linux-gnu \
             /lib/x86_64-linux-gnu /usr/lib/x86_64-linux-gnu \
             /lib/i386-linux-gnu /usr/lib/i386-linux-gnu /lib /usr/lib; do
      [ -e "$d/$so" ] && { found="$d/$so"; break; }
    done
    [ -n "$found" ] || MISSING="$MISSING $so"
  done
fi
if [ -n "$MISSING" ]; then
  echo "   [ERROR] LinBPQ needs libraries that are not installed:$MISSING"
  echo "           Find the package for each with:  apt-file search <name>"
  if [ -n "$SUF" ]; then
    echo "           then install it for the 32-bit side, e.g.:"
    echo "               sudo apt-get install -y libasound2t64:armhf"
  else
    echo "           then install it, e.g.:"
    echo "               sudo apt-get install -y libasound2t64"
  fi
  echo "           Debian renamed some of these (libasound2 -> libasound2t64),"
  echo "           so if apt says 'no installation candidate' it will usually"
  echo "           name the replacement in its own message. Then run:"
  echo "               sudo systemctl start linbpq"
  exit 1
fi
echo "   [OK] every library LinBPQ needs is present"

cat <<DONE

Done. LinBPQ is installed but not configured yet -- $BPQ/bpq32.cfg is a
starter file with CHANGEME in it. Do NOT edit it by hand: paredn-setup writes
it, and linmail.cfg with it, from the answers you give once.

Next:
  1. Install PAREDN Webmail: in its folder, bash linux/install.sh
     (LinBPQ address 127.0.0.1, port 8080, webmail port 3000).
  2. Run the setup wizard, which configures this node and the webmail:
         bash $SARA_DIR/pi/paredn-setup.sh
     It asks for your callsign, passwords, radio, ports, forwarding partners
     and RMS gateways, then writes every config and starts the services.
  3. Check the station over:
         bash $SARA_DIR/pi/paredn-selftest.sh

Or do all of that from one menu, which is easier:
         bash $SARA_DIR/pi/paredn-menu.sh

If you would rather configure the node yourself, start it with
sudo systemctl start linbpq and use Mail Mgmt at http://<pi-address>:8080/ --
but then every forwarding entry needs a user record of the same name, or
LinBPQ drops it.
DONE
