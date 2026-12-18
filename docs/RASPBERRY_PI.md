# SARA FM on a Raspberry Pi

SARA FM runs on a Raspberry Pi with no screen. You set it up and run it from a
web page on your phone. A Pi, a USB audio interface and an FM radio make a
low-power Winlink station for a go-kit, or a small always-on gateway.

> **Status (0.9.184): in service on the air.** DW3IRF runs this as a
> standalone client station -- SARA FM, LinBPQ and PAREDN Webmail on one Pi 4
> -- passing real Winlink traffic. Measured on that station: **8499 bps** on a
> short local path at 64QAM Wide C, and **900-1040 bps** over a normal VHF FM
> hop. Please still report how it goes on your Pi model and interface.

## Two ways to install

Pick one. Most people want the first.

| | Use it when | What you get |
| --- | --- | --- |
| **PAREDN station** | You want mail on your phone: a full Winlink station | SARA FM + LinBPQ + PAREDN Webmail, all configured from one set of answers |
| **Modem only** | You already have a node, or you are using Pat, or you just want to test the modem | SARA FM alone, on port 8090 |

The PAREDN station route is the one PAREDN volunteers use, and the rest of
this guide assumes it unless a section says otherwise.

**Do not hand-edit `bpq32.cfg`.** The setup wizard writes it, and
`linmail.cfg` with it, from answers you give once. They are generated files.
Editing them by hand means your changes disappear the next time anything is
regenerated, and filling in passwords by hand is where mistakes happen.

## What you need

| Item | Notes |
| --- | --- |
| Raspberry Pi 4 or 5 | Recommended. Pi 3B / 3B+ should also work. |
| microSD card, 16 GB+ | Raspberry Pi OS **Bookworm**, Lite (no desktop) is enough |
| USB audio interface | RA-Board / DX1PRD CM108 interface, Digirig, AIOC, SignaLink, or any CM108 dongle |
| FM radio + cable | As for the Windows version |
| Power | Official supply or a 5 V USB-C pack. Pi 4: about 3-6 W |

**PTT options:**

| PTT setting | Use it for |
| --- | --- |
| **CM108** | RA-Board, DX1PRD interface, AIOC, most CM108 dongles: PTT through the USB sound card |
| **RTS** / **DTR** | Digirig and other USB-serial keying. Set *Serial port* to e.g. `/dev/ttyUSB0` |
| **Pi GPIO** | A Pi pin driving a transistor or opto-isolator on the radio's PTT line. Default BCM 17 (header pin 11). Never connect a GPIO pin straight to the radio |
| **VOX** | SignaLink and other VOX interfaces. Fine for a test, poor for a node |

## Install a PAREDN station

1. Flash **Raspberry Pi OS (64-bit) Bookworm** with Raspberry Pi Imager. In
   the Imager settings, set a user name and password, Wi-Fi, and turn on SSH.
2. Copy both folders to the Pi -- `sara-fm` and `paredn-webmail` -- for
   example with `scp` from your PC:

   ```
   scp -r sara-fm paredn-webmail YOURUSER@<pi-address>:~/
   ```

   They must end up as `~/sara-fm` and `~/paredn-webmail`. That is where the
   services look for them.
3. Log in over SSH and run the modem installer once, which also gives you the
   menu:

   ```
   cd ~/sara-fm
   bash pi/install_pi.sh
   ```

4. From now on, one word gets you the station menu from anywhere:

   ```
   paredn
   ```

5. Choose **Install everything (a new station, start to finish)**. It asks for
   your callsign and then runs four stages:

   | Stage | What it installs |
   | --- | --- |
   | 1 of 4 | SARA FM, the modem |
   | 2 of 4 | LinBPQ, the node (downloads G8BPQ's LinBPQ) |
   | 3 of 4 | PAREDN Webmail, the mail page |
   | 4 of 4 | Your station's settings -- the wizard below |

   If `~/paredn-webmail` is not there, stage 3 is skipped with a message and
   you can install that part on its own later.
6. Reboot when it asks. The USB permission rules and your group memberships
   need it.

### Run it as your normal user

The menu refuses to start under `sudo` and says so. It asks for sudo at the
individual steps that need it. Running the whole thing as root would leave
files in `/root` and config owned by the wrong user.

### The unzip folder is disposable -- but install from the right place

A station's parts live at `~/sara-fm` and `~/paredn-webmail`, and the services
point there. If you unzip a new version somewhere else, install it through the
menu's **Install or update one part**, which puts the files where they live
first and installs them from there. Installing directly out of an unzip folder
once pointed `sara-fm.service` at that folder; deleting it afterwards stopped
the station.

## The setup wizard: what it asks

`paredn` → **Station settings**, or directly:

```
bash ~/sara-fm/pi/paredn-setup.sh
```

The first run walks through the questions. Every run after that opens a menu,
so changing the radio later does not mean reinstalling anything.

Everything is kept in **`/etc/paredn/station.conf`**, readable only by you, and
every component config is generated from it.

**What this station is for**

| Profile | Meaning |
| --- | --- |
| Go-kit / client | Your own mail, out to the network's gateways. Nothing advertised, nobody connects in. SSIDs are worked out for you -- you never see one. |
| Portable node | A hilltop or temporary digipeater others route through. |
| Full gateway | BBS, chat and RMS for the network. |

**Your station** -- callsign, grid square, your first name as it appears on
your mail, town, the hierarchical route for your area (PAREDN default
`NCR.LUZ.PHL.ASIA`) and your home BBS in full.

**Passwords** -- typed blind and never shown again: the sysop password for the
node, the password for logging into your own mail, and your Winlink password.

**Radio interface** -- which PTT method, and the GPIO pin if you chose GPIO.
The sound device and the levels are set on SARA FM's own web page, not here.

**Network** -- the four ports, which you can leave alone:

| What | Default port | Page |
| --- | --- | --- |
| SARA FM (radio) | 8090 | `http://<pi>:8090/` |
| PAREDN Webmail (mail) | 3000 | `http://<pi>:3000/` |
| LinBPQ (node management, BPQ WebMail) | 8080 | `http://<pi>:8080/` |
| SARA FM KISS (LinBPQ connects here) | 8105 | none |

On a client station only the Pi itself may log in as sysop.

**Field Wi-Fi** -- on by default. With no known network around, the station
becomes its own, so phones can still reach the mail page at
`http://10.42.0.1:3000/`. The Wi-Fi password must be at least 8 characters, or
the word `open` for none at all.

**Where your mail goes.** Two different questions, and it is worth being clear
about which is which:

- **Forwarding partners** carry your *packet* mail onward. For a client
  station this is **one** entry: your home BBS, which is already filled in for
  you -- `DV1UK-4:Home BBS` or whatever yours is. Press Enter and you have a
  correct client station.
- **RMS gateways** carry your *email* out. Callsigns with their SSID, best
  first: `DV1UK-10,DX1FLR-10`. They are tried in turn, five seconds apart.

> **One uplink, not a list (0.9.184).** This question used to invite a list of
> partners, and a list is what caused trouble in the field: every partner was
> written as able to carry mail for the whole area, so a single bulletin went
> on the air once *per partner*. A client has one uplink -- its home BBS -- and
> that station routes onward, which is what the hierarchical address is for.
> Only a station that forwards for others needs a second partner.
>
> Adding a partner here is also not how a station appears in the mail page's
> dropdown. That list comes from the station list, so every PAREDN station is
> in it whatever you answer here.

Do **not** type `RMS` as a forwarding partner. `RMS` is the name of the entry
your email leaves by, not a station anyone can call.

### What the wizard writes

| File | Note |
| --- | --- |
| `/etc/paredn/station.conf` | Your answers. Mode 600 -- it holds passwords |
| `~/linbpq/bpq32.cfg` | Generated. Previous kept as `bpq32.cfg.bak`. Mode 600 |
| `~/linbpq/linmail.cfg` | Generated **only if there is none** -- LinBPQ owns this file and rewrites it as it runs, so your Mail Management settings are never overwritten. Mode 600 |
| `~/linbpq/Standard_Templates`, `Local_Templates` | Created. LinBPQ **crashes** when a Winlink form is opened and these are missing |
| `~/paredn-webmail/app/paredn-config.txt` | Generated: where LinBPQ is, and which ports |

`linmail.cfg` holds your Winlink password in clear -- that is how LinBPQ
writes it, and LinBPQ ships it world-readable. The wizard sets mode 600, and
the self-test fails if it ever becomes readable again. If you back it up, keep
the backup private.

## Check the station over

```
paredn            # then: Check the station over
```

or directly:

```
bash ~/sara-fm/pi/paredn-selftest.sh
```

This is quicker than any amount of guessing, and it catches most of what goes
wrong on a new install. Among other things it checks:

- a capture device exists, and a USB audio interface is actually plugged in
- **Auto Gain Control is off** -- with it on, reception is ruined
- the capture level, and whether the input is clipping
- whether PCM playback is padding your transmit audio
- a CM108 interface is on USB and `/dev/hidraw*` exists, so PTT can key
- each service is installed, enabled and running
- whether LinBPQ has been restarting repeatedly in the last hour
- something is listening on each of the four ports
- the KISS link: whether LinBPQ is actually on the modem, or the last event
  was a disconnect
- the Winlink form directories exist and are not empty
- `linmail.cfg` and `station.conf` are private

## Set the interface's own mixer first

A USB sound interface on Linux has its own volume controls, separate from
anything in SARA FM, and they start wherever ALSA left them. The self-test
checks all of this and tells you what is wrong, which is the easy way. By
hand:

**Find your card number first.** It is whatever `arecord -l` reports, and it
is not always 1 -- a Pi with HDMI audio and a USB interface can put the
interface on card 3. Every `amixer` command below needs that number. Given the
wrong one, `amixer` says `invalid card` and nothing else, which reads like a
broken interface:

```
arecord -l                       # "card 3: Device [USB Audio Device] ..."
amixer -c 3 scontrols            # what this card actually has
```

Three controls matter:

- **`PCM` (playback)** is every bit of transmit audio. A new interface can
  come up at `[-20.00dB]`, which is a tenfold pad *below* SARA FM's TX level
  and below the interface's own trimmer -- maximum on both still gives weak
  audio. Set it to 100%.
- **`Auto Gain Control`** must be **off**. With it on, the capture gain moves
  by itself: the RX level will not follow your adjustments, and a frame
  arriving after a quiet moment can have the gain pulled out from under it,
  which looks exactly like a receiver going deaf.
- **`Mic` (capture)** is the one to tune, and there is no number that fits
  every interface. **Measure instead of guessing.** With SARA FM stopped and
  the radio's squelch open:

```
arecord -D plughw:3,0 -V mono -f S16_LE -r 48000 -d 10 /dev/null
```

  That draws a live bar. Set `Mic` so **hiss sits at 10-15%** of full scale,
  then check a real signal lands around **25-40%**. Field (DW1IRF-5): AGC off
  with `Mic` at its maximum (+23 dB) put open-squelch hiss alone at **99%** --
  the input clipped, every preamble was rejected as `low_preamble_snr`, and
  the station looked stone deaf while transmitting perfectly. 30% was right
  for that interface; another may want 60%.

```
amixer -c 3 sset 'Auto Gain Control' off
amixer -c 3 sset Mic 30%         # then MEASURE, as above
amixer -c 3 sset PCM 100%        # turn SARA FM's TX level down first
sudo alsactl store               # keep it across reboots
```

Turn the TX level down before raising PCM: ten times the audio into the radio
is ten times the deviation. Then run Auto-Tune, aiming for **-12 dBFS** on
receive.

If SARA FM ends up with a large digital RX gain (say +40 dB) to reach that, the
interface's own `Mic` is probably set too low. Raising `Mic` and re-tuning
gives the same level with less gain after it, which is the better place to make
it up.

## ALSA's startup noise is normal

Every run prints a couple of dozen lines like `Unknown PCM hdmi`,
`cards.pcm.phoneline`, `jack server is not running`. That is PortAudio walking
every ALSA device on the Pi and complaining about the ones that do not exist.
Nothing is wrong and nothing needs fixing; SARA FM's own log (`logs/`, not
`journalctl`) is where its messages go.

## If PTT won't open ("open failed")

The installer sets the permissions, and they take effect after the reboot it
asks for. If Start still fails with `PTT (CM108): open failed`, check which
door hidapi is using:

```
cd ~/sara-fm && venv/bin/python -c "import hid; print([d['path'] for d in hid.enumerate()])"
```

- `/dev/hidraw0` -- the hidraw backend. `ls -l /dev/hidraw*` should show group
  `plugdev`, and `groups` should list `plugdev` for you.
- `1-1.4:1.3` -- the **libusb** backend, which `pip install hidapi` builds by
  default. It opens the USB node instead: `ls -l /dev/bus/usb/001/003` (the bus
  and device numbers come from `lsusb`) should show group `plugdev` too.

The installer writes rules for both (`/etc/udev/rules.d/99-sara-fm.rules`). If
you added the interface after installing, unplug and replug it, or:

```
sudo udevadm control --reload-rules && sudo udevadm trigger
```

For an interface that is not a C-Media `0d8c` or an AIOC, add its own line with
the vendor ID that `lsusb` reports.

## First run from your phone

1. Connect the phone to the same network as the Pi, or to the Pi's own field
   Wi-Fi.
2. Open `http://<pi-address>:8090/`. The installer prints the address, and
   `hostname -I` on the Pi shows it too.
3. **Setup tab:**
   - enter your callsign
   - pick the USB audio interface as both *Input* and *Output device*
     (it is listed like `USB Audio Device: - (hw:3,0)`)
   - pick the PTT method
4. Tap **Save settings**, then **Test PTT (2 s)** and watch the radio key.
5. **Radio tab:** pick the target station, tap **Start**, then **Tune**.

| Tab | What it has |
| --- | --- |
| **Radio** | RX level, S/N and speed meters; TX / RX / DCD / TCP lamps; the Tune answer; Start, Ping, Tune, Tune 10 s and TX anyway |
| **Chat** | SARA Chat: direct messages, the NET room, CQ and check-in |
| **Log** | SARA FM's log, live |
| **Setup** | Callsign, levels, devices, PTT, DCD mode, gateway and digipeater |

**Who can open the page:** access follows the KISS "Allow from" rule. By
default that is private addresses only: the Pi itself, LAN, AREDN and
Tailscale. As with KISS, there is no password, so anyone who can open the page
can transmit. Keep the Pi off public networks.

## Field Wi-Fi

The wizard turns this on by default, and the menu has **Field Wi-Fi** to
change it. With no known network around the station becomes its own, so phones
can join it and reach the mail page. On that network the Pi is `10.42.0.1`:
the mail page is `http://10.42.0.1:3000/` and the radio page
`http://10.42.0.1:8090/`.

By hand, if you prefer:

```
sudo nmcli device wifi hotspot ifname wlan0 ssid SARA-FM password "choose-a-password"
sudo nmcli connection modify Hotspot connection.autoconnect yes
```

## Using the mail page

SARA FM's page has a green **Mail** button that opens it, or go to
`http://<pi>:3000/` directly. Add both to the phone's home screen.

A few things worth knowing, all of them learned in the field:

**Several recipients** are separated by a semicolon -- `k6irf@yahoo.com;
dw1irf@winlink.org`. Commas, spaces or one per line work too; the page tidies
them up and each address becomes its own message. This needs webmail 1.20.0 or
newer: older versions joined them into one address that cannot exist, which a
gateway accepts and nobody receives.

**BBS or Gateway?** They are not interchangeable. The **Gateway** button sends
*email* out through an RMS gateway. The **BBS** button sends *packet* mail to a
BBS. A packet address sent through a gateway will go out and come back as an
error, because it is not an email address.

**Disconnect**, under the BBS and Gateway buttons, ends a session that is going
nowhere. It asks the node to hang up, so the far station is told and the
session finishes properly. It takes about ten seconds and counts down: a
connect script is a list of gateways to TRY, so simply hanging up would send
the node on to the next one, and the station holds that list away from it until
the run is over. On a healthy link carrying mail, expect some back and forth
first -- AX.25 finishes what is in flight. A dead gateway drops at once.

**A message marked Forwarded that nobody received** may have been refused. A
partner answers each proposal `FS Y` or `FS N`, and BPQ32 records both as
Forwarded; the message list reads the BBS log and shows which it really was.

**The transfer bar** measures the *compressed* size, which is what actually
goes on the air -- FBB compresses text by roughly half, so a 19 kB message is
about 10 kB of transmission. The session times are shown when it finishes, for
comparing speeds between modes and paths.

**If the page looks like an old version**, it says so itself: an orange bar at
the bottom reads "This page is an old copy", with a Reload button. No bar means
the page is current.

**Form addresses.** Some PHILIPPINE Forms are shipped with their destination
addresses removed, so the public repository publishes nobody's address. Set
them once in **Settings > Form addresses** -- the SMS gateway and the Welfare
Bulletin Board. Until you do, those forms show an orange "address not set"
banner rather than looking fine and going nowhere.

## VARA FM through VerityRF (0.9.224, being tested)

SARA FM can also reach VARA FM stations through PAREDN's VerityRF, as on
Windows. The Pi builds its own VerityRF once:

1. Copy PAREDN's VerityRF source zip (`verityrf-0.1.28-paredn.2-source.zip`
   or later) to the Pi:
   ```
   scp verityrf-0.1.28-paredn.2-source.zip YOURUSER@<pi-address>:~/
   ```
2. Build it. This installs Rust and the sound library, and takes about
   30-60 minutes on a Pi 4:
   ```
   bash ~/sara-fm/pi/build_verityrf_pi.sh ~/verityrf-0.1.28-paredn.2-source.zip
   ```
   It ends with "shared radio lock: yes", the version, and the sound cards
   VerityRF sees, and puts VerityRF in `~/sara-fm/verityrf/`.
3. Restart SARA FM: `sudo systemctl restart sara-fm`.

From the phone:
- **VARA Ping** and **VARA Tune** are on the main tab, and the answer shows
  under the status line.
- The **VARA drive level** is in Settings. VARA Tune saves one per station.
- A VARA Ping while LinBPQ is connected but idle briefly drops LinBPQ's KISS
  link; LinBPQ connects again by itself. While a Packet session is moving
  data, the ping is refused.

**Mail through VARA FM gateways (LinBPQ, 0.9.225).** Once VerityRF is built,
re-run the setup (`paredn` > setup, or `paredn-setup`). bpq32.cfg then gets
a **VARA FM port (port 2)** on SARA FM's VARA port. LinBPQ stays connected
to it, and SARA FM answers it while its own modem runs. Only when LinBPQ
calls a VARA FM gateway does SARA FM switch to VerityRF. It switches back
about 8 s after the call ends. The Pi can't be called on VARA FM; it is a
client.

Name a VARA FM gateway with **VARA:** in front in the RMS gateways answer,
e.g. `DV1UK-10,VARA:4I1JKA-10`. Its connect script line becomes
`ATT 2` then `C 4I1JKA-10` (attach VARA port 2, then call) instead of `C 1 ...` (SARA FM). linmail.cfg is only
written when there is none, so on a station that already has one, edit the
RMS forwarding entry's connect script in LinBPQ's Mail Management instead:
make it two lines, `ATT 2` and `C 4I1JKA-10`.

SARA FM finds the RA-Board's sound card for VerityRF by its ALSA card number.
If VerityRF can't open it, the log says so: send the station report.

## Modem only (no node, no mail page)

If you only want the modem:

```
cd ~/sara-fm
bash pi/install_pi.sh
sudo reboot
```

That installs the packages SARA FM needs, gives your user access to USB PTT,
serial ports and GPIO, runs the self-test, and sets SARA FM to start at boot as
the service `sara-fm` with the web page on port 8090. It also installs the
`paredn` command, so you can add the rest later if you change your mind.

## With Pat (Winlink client for go-kits)

Pat reaches SARA FM through the Linux kernel's AX.25 support. `socat` bridges
the KISS TCP port to a virtual serial port, and `kissattach` turns that into an
AX.25 interface called `sarafm`.

1. Install Pat (from its GitHub releases page) and the AX.25 tools:

   ```
   sudo apt install ax25-tools ax25-apps
   ```

2. With SARA FM running, attach the port. Repeat this after every reboot, or
   add it to a startup script.

   ```
   sudo pi/pat_ax25.sh YOURCALL-7
   ```

3. In Pat's configuration (`pat configure`), set the AX.25 engine to `linux`
   and the port to `sarafm`.
4. Connect: `pat connect ax25:///DV1UK-10`, or use Pat's web interface.

The kernel's AX.25 stack doesn't use KISS ACKMODE. The helper therefore sets
the kernel's retry timer to 20 s, like `FRACK=20000` in the BPQ32 example. If
you see needless repeats, raise it.

> The Pat route has not been field-tested. LinBPQ is the tried path, since it
> is the same as BPQ32.

## Day-to-day commands

| Command | What it does |
| --- | --- |
| `paredn` | The station menu: install, settings, check, sound, Wi-Fi, services, backup |
| `sudo systemctl status sara-fm` | Is the modem running? |
| `journalctl -u sara-fm -f` | Its output, live |
| `sudo systemctl restart sara-fm` | Restart, e.g. after updating the files |
| `sudo systemctl disable --now sara-fm` | Stop it starting at boot |
| `venv/bin/python sara_pingpong.py --web` | Run it with its window on a Pi desktop, plus the web page |
| `sudo /usr/local/sbin/paredn-powerdown shutdown` | Shut the station down in the right order (0.9.161+) |

The menu shows the version of the modem that is **running**, not what is on
disk, and says `restart it` when the two differ. After an update that is the
first thing worth knowing.

### Shutting down

Do not pull the plug. The webmail has **Settings > Station power > Shut down**,
which is the easy way in the field, and the command above is the same thing.
Either way, wait for the green light on the Pi to stop flickering before
unplugging it.

Two things need the care. LinBPQ writes its message database as it works, so it
is stopped first and alone; killed mid-write, the index can describe messages
that are not there. And Linux holds written data in RAM before it reaches the
SD card, as does the card's own controller -- power cut with those buffers
dirty is the usual way a Pi card is wrecked, and it takes the whole filesystem
rather than one file. So the writes are synced and the halt is left to systemd,
which unmounts properly.

By hand, if you prefer:

```
sudo systemctl stop paredn-webmail linbpq sara-fm
sudo shutdown -h now
```

Settings, logs and chat history are kept in the `sara-fm` folder, as on
Windows. To update, use the menu's **Install or update one part** so the files
go where the services expect them.

## How much of the Pi it uses

On a desktop PC, decoding uses about 2-3 % of one core while frames are
arriving, and 0.3 % on an idle channel. A Pi 4 should need several times that,
an estimated 10-20 % of one core -- DW3IRF runs the modem, LinBPQ and the
webmail together on a Pi 4 continuously. A Pi 3 has less headroom; watch for
"not keeping up" warnings in the log. If they appear, **Slow PC mode** (Setup)
gives the sound card more slack.

## Troubleshooting

| Problem | What to check |
| --- | --- |
| Page doesn't open | Is it running (`systemctl status sara-fm`)? Is the phone on the same network? Try the address from `hostname -I`. Since 0.9.82 the page is on port **8090** |
| Mail page doesn't open | Is the webmail running (`systemctl status paredn-webmail`)? Is LinBPQ running (`systemctl status linbpq`)? Check the port it is actually on: the unit description may say 3000 while `paredn-config.txt` sets something else |
| **Transmit works, receive is dead** | Before touching the mixer, check the audio cable and the jacks at both ends. A loose plug on the radio's speaker output gives exactly this: perfect TX, nothing decoded, and mixer levels that look entirely healthy. Field (DW3IRF): a jack that had worked for weeks |
| Nothing at all is happening | Is the modem even running? `pgrep -af sara_pingpong` and `systemctl status sara-fm`. A service can sit `inactive (dead)` after a failed start, and every audio symptom then looks like a hardware fault |
| `amixer` says `invalid card` | Wrong card number. `arecord -l` gives the real one; it is often not 1 |
| "No RA-Board (CM108) detected" | Reboot after installing, so the USB permission rule and group take effect. `ls -l /dev/hidraw*` should show group `plugdev` |
| No sound devices listed | Tap **Find devices**. Run `arecord -l` and `aplay -l`: the interface should be listed |
| Serial PTT error | Check `ls /dev/ttyUSB*` and that your user is in `dialout` (`groups`) |
| Pi GPIO PTT error | The user must be in `gpio`; check the pin number (BCM, not header pin) |
| LinBPQ keeps restarting | The self-test counts restarts in the last hour. `journalctl -u linbpq` for the reason |
| LinBPQ crashes when a form is opened | `~/linbpq/Standard_Templates` is missing or empty. Run the wizard's **Write configs** step |
| The menu does nothing on a slow SSH link | Give it a moment to draw. Running it twice gives two menus reading one keyboard |

If LinBPQ won't start at all, check `journalctl -u linbpq` and send the output.
Its Pi download is a 32-bit program; on 64-bit Raspberry Pi OS the installer
adds the 32-bit libraries it needs.
