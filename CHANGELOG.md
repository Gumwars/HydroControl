# Changelog

## [0.9.12] — 2026-12-15

### Security: root no longer runs the checkout

The last item from the 2026-11-18 review. A default install ran the root
daemon, the boot and resume units and the LPP sidecar straight from the
checkout, through `WorkingDirectory` and `PYTHONPATH`, so anything that could
write to the checkout could change what root ran at the next restart.

`sudo ./install.sh` now copies the files git tracks to `/opt/hydrocontrol`,
owned by root and writable by nobody else, and writes every unit and the
`hydrocontrol` launcher to run from there. Untracked files and symlinks are
never copied (a probe dump or a link into your home has no place in a tree
root runs), and the copy records the commit it came from, since `/opt` has no
git to ask. It is built beside the old one and swapped in whole.

**Updating is one command:** `git pull && sudo ./install.sh`. It replaces the
copy and restarts the daemon if it was running. The by-hand `rsync` from the
v0.9.9 note is no longer needed. Its `90-hardening.conf` drop-ins point at the
same place the units now do, so they keep working and can be left or removed;
the installer warns about any drop-in that points elsewhere.

### The DMS flyout, rebuilt to match the shell

The flyout now follows the layout of DMS's own popouts, so it reads as part of
the shell rather than a page on top of it:

- a hero card with the CPU temperature on a ring that turns amber above 78 °C
  and red above 88 °C, the mode and PL1, and the power trace under it;
- grouped tiles for the GPU, package power and CPU fan;
- section titles in the shell's accent colour, and segmented controls that fill
  the width, with icons and no check marks;
- the machine's own modes folded under your presets.

**It gained the CPU temperature limit:** a switch, "Throttle at __ °C" and Set,
with the limit in force in its header. As in the app, nothing is written until
Set or Enter.

**It no longer runs off the bottom of the screen.** DMS sizes a popout to its
contents with no limit, and with the new card the flyout grew taller than the
laptop screen. Its body now scrolls inside the room the screen leaves.

### Corrections

**"There is no ACPI mux" was wrong.** The GPU-mode research searched only the
DSDT. The firmware also carries NVIDIA's display-switching table in an SSDT
(`NvDDSN20`, with `MXDM` and the mode byte `DPMF`), which a Windows tool,
MechControl-RE, uses to enable Advanced Optimus. On Linux nothing changes:
NVIDIA's Linux driver has no live display switching, so the GPU mode still
needs a reboot. DESIGN.md §7.7, HANDOFF.md and the README are corrected.

849 tests.

## [0.9.11] — 2026-11-26

### CPU temperature limit

Performance has a new card: **CPU temperature limit**. Type the temperature the
CPU should slow itself down at and press Set. On this CPU, TjMax is 100 °C, so
95 is an offset of −5 and 85 is −15. It accepts whole degrees from 60 to 100 °C.
Switch it off to hand the limit back to the firmware, whose default for
Balanced is 95 °C (−5). The card also shows the limit the CPU is actually
running, and says so when that isn't the one you set.

**It is set the way Control Center sets it.** Read from the Windows service:
the limit lives at EC `0x0786` (bit 7 enable, the low bits the offset), and
Control Center writes it there on every profile apply and nowhere else.
Measured on this machine:

- the EC puts the setting into the CPU within a second of it changing;
- it does so only when that byte changes, so a boot, which resets the CPU to
  the firmware's default, leaves the CPU disagreeing with the EC;
- unplugging AC, toggling the custom profile and an s2idle suspend leave it
  alone.

So the daemon re-applies it at boot and resume, and re-writes it whenever the
CPU isn't running the enabled limit, even if the EC byte already matches. The
runs are in `TCC-OFFSET-TESTS.md`.

### HydroControl in the DMS bar

`dms-plugin/hydrocontrol` is a bar widget and flyout for DMS, on Hyprland or
niri. The bar shows the CPU temperature or package power. The flyout carries
the controls reached for most:

- live temperatures, package power with a one-minute trace, and fan speeds;
- power mode, your presets or the machine's own;
- charging mode, the charge limit and Power Saver;
- fans, firmware or a preset curve;
- the GPU mode, shown only: switching it opens the app, because it is a
  firmware write that needs a reboot.

It uses the shell's own theme, and is a client of the daemon running as you.
See its README to install it.

### Corrections

**A probe and the daemon could read each other's EC answers.**
`/proc/acpi/call` is one shared request/response file, and only threads within
one process were serialised. Every EC access now also takes a lock in
`/run/hydroc`, with the 6 ms settling time kept across processes.

819 tests.

## [0.9.10] — 2026-11-23

### The window no longer costs a core to leave open

On a machine running on the NVIDIA GPU alone, the window turns off WebKit's
DMA-BUF renderer to avoid a display bug, and WebKit then draws every frame on
the CPU. A pulsing status dot that never stopped held the window at about 105%
of a core, with temperatures to match. The dot is now steady, nothing in the
page animates forever, and in that rendering mode the window also drops the
meters' transitions. Measured with the same renderer settings: **105% before,
7% after**. Machines that render on the GPU keep the smooth meters.

### Changes need the HydroControl app

The daemon runs as root on loopback, and loopback is shared by every account,
container and sandboxed app on the machine. The existing checks stopped web
pages but not a local process, which sends no `Origin` at all. Every change now
needs a token from `/run/hydroc/token`. Only root and the person at the keyboard
(the active user on the seat, as logind sees it) can read it, and it is
re-issued when that person changes. There is nothing to install and no group to
join. The window passes the token for you. Opened in a plain browser, the page
is read-only. Scripts send it as a header:

```bash
curl -H "X-HydroControl-Token: $(cat /run/hydroc/token)" -X POST ...
```

### One telemetry read for every client

Each telemetry request used to read the EC itself, so EC traffic grew with every
client polling it. Sustained EC traffic has stopped the fans before. Readings are
now taken at most once every 0.9 s and shared, which is what makes a desktop
shell widget safe to add next.

### Corrections

**hydroc-apply failed on some boots, with every setting applied.** It sets Num
Lock with a keypress and checks the keyboard LED. The DMS greeter's niri turns
Num Lock on by itself just before, so the LED could read off, the press then
turned Num Lock *off*, and one failed key failed the whole unit. At boot the
keys are now left to any compositor other than Hyprland, whose state can't be
read directly. A lock key that does not take is a warning, never a failed unit.

780 tests.

## [0.9.9] — 2026-11-18

### Security: two ways from your account to root

Both were found in an audit of the OS this runs on. Neither needed a password.

**Root imported Python from every home directory.** Keyboard RGB needs
ite8291r3-ctl, which pipx keeps out of the system path, so kbctrl searched
every home on the machine for it and put each one's pipx venv and
`~/.local/lib/python*/site-packages` first on the import path — inside the
daemon, which runs as root. A file any account dropped into its own
site-packages ran as root the first time the keyboard was touched, ahead of the
standard library. As root, kbctrl now looks only at a global pipx install, and
only when that whole tree is root-owned and writable by nobody else.

**The window ran your checkout's code through pkexec.** Repair ran
`pkexec bash install.sh` from the checkout, and starting the daemon without its
service ran the checkout's package. Whatever could edit the checkout decided
what you then approved in a genuine password dialog. pkexec is now only offered
a tree that root alone can change, and Repair refuses otherwise.

**Keyboard RGB needs a reinstall.** A copy of ite8291r3-ctl in your home is now
deliberately not loaded by the daemon:

```bash
sudo pipx install --global ite8291r3-ctl
```

**Not fixed yet.** A default install still runs the root daemon directly from
the checkout, so anything that can write to the checkout can still change what
root runs at the next restart. Until the installer deploys a root-owned copy
itself, the upgrade note shows how to do it by hand. The local API also still
accepts any process on the machine that sends no `Origin` header.

### A quieter interface

Green now marks selections, the power trace and the fan curve, and nothing
else: meters and slider fills are neutral, and temperatures still turn amber
above 78 °C and red above 88 °C. The background washes, glows, glass title bar
and glossy logo are gone. Spacing sits on a 4 px grid, type uses six sizes
instead of eleven with nothing under 11 px outside the keycaps, and section
labels are in sentence case. The power chart is now the largest thing on
Overview, and the fan curve's labels stay readable at any window width.

### Corrections

**The window was blank for 5–10 seconds on first load.** It made about fifteen
requests one after another before drawing anything. The sidebar now appears at
once and the page as soon as the first readings arrive, in under two seconds.

**Hardware Differed showed raw keys** such as `"long_haul"`. It now uses the
names the rest of the interface uses.

### Also

`CHARGE-TEST-PLAN.md` lists the tests the charge threshold still owes,
starting with whether it works without a deep discharge first.

759 tests.

## [0.9.8] — 2026-10-25

### The charge threshold reaches the hardware

0.9.1 put the threshold control back in the UI, and on this machine it has
read "not available" ever since. The app only offers it when the driver
exposes `charge_control_end_threshold`, and the driver only does that when
its HYDROC-16 entry claims a charge limit — which it had stopped doing on
2026-08-30, when the threshold was believed inert, and never started again
when that was shown to be wrong. The control was restored; the claim was not.

The driver now claims it. Nothing else about the driver changed: reading,
writing and restoring the threshold after sleep were already correct, and
the write is the same one that stopped a charge at 60 in the original test.

What 0.9.1 said still holds. Above roughly 75 the setting does nothing,
because a fixed hold at about 4.175 V per cell stops the charge first, and
the number set will not match where charging stops.

**This release needs the kernel module reinstalled.** A daemon restart is not
enough: `sudo ./install.sh --module` rebuilds the module and reloads it, with
no reboot. The **Repair** button does the same.

### Corrections

**The documentation still called the threshold inert.** `DESIGN.md`,
`HANDOFF.md` and the daemon's own comments said the EC never enforces it.
Those entries are kept as the record of how a default of 80 hid the
threshold for a month, and marked superseded.

748 tests.

## [0.9.7] — 2026-10-19

### A new look

The interface takes on the HydroControl GUI polish design: darker layered
surfaces, the same green accent, and a title bar that shows the machine it is
running on and the three things that decide whether a setting takes effect —
the daemon, the custom-profile latch, and the PL1 the EC holds. The sidebar
uses icons and folds into a rail on narrow windows.

**Pick how readings are drawn.** Gauge, Bars, Ramp or Radial, from the
switcher in the title bar — Bars by default. CPU, GPU and battery follow it,
temperatures turn amber above 78 °C and red above 88 °C, and the power chart
changes with it. The choice is remembered by the window, not the hardware
profile, so it never shows as drift.

The design was ported onto the working interface rather than swapped in: it
ran on placeholder data and covered about half of the app. Nothing was
removed, and none of its placeholder text came across.

### Corrections

**The keyboard stayed dark after sleep.** It comes back from sleep at
brightness 0, and nothing resent its lighting — the old kbctrl daemon used to,
and the resume service cannot reach the keyboard because the daemon owns it.
The daemon now notices a wake and resends the level the keyboard should have,
including battery lighting's dimmed or off level when unplugged. Colours and
effects survive sleep on their own; only the brightness had to come back.
Needs `hydroc-server` running.

**"charge_threshold: hardware had None" at every boot and resume.** The
v0.9.5 fix reached the drift banner but not the boot-time record, which
compared the same missing value. It no longer counts a value it could not read.

748 tests.

## [0.9.6] — 2026-10-19

### Lighting on battery

**Keep · Dim · Off** for the keyboard and chin bar while unplugged, on the
Battery page. Unplugging applies it; plugging in gives back what was there.
USB-C counts as plugged in — `AC0` reads offline while charging over it.

Only the keyboard's brightness is touched, never its effect or colours, and
with a command that carries no save byte, so unplugging all day writes no
flash. The level before dimming comes back on AC — unless you picked a new one
on battery, which is yours. A boot or resume on battery no longer relights a
chin bar battery lighting switched off.

The saving was measured when this was written but the figures were not kept,
and the probe below cannot price the lights (hydroc-server owns the keyboard),
so it is not quantified here.

### Power Saver

New, and not from Control Center: a battery mode built from what measured as
worth having on this machine. **Auto** engages when you unplug (USB-C counts as
plugged in) and gives everything back when you plug in; **On** and **Off** pin
it. On the Battery page, above lighting.

While engaged: Wi-Fi power save, PCI runtime power management, audio codec
power save, the `power-saver` platform profile, lights off, and brightness
capped at 50 % — lowered, never raised.

**Measured before it was built.** `power_saver_probe.py` adds one lever at a
time on battery and reads the draw from the battery itself. Idle went from
24.3 W to 19.6 W, video from 37.3 W to 34.4 W, with ~4 W more from the
brightness cap at full brightness. About 1 W of the idle figure was audio and is
probably noise — CachyOS already powers the codec down on battery (below) — so
call it −15 %: Wi-Fi power save and PCI runtime PM are the real saving. Two
levers that sounded right measured as
nothing and were left out: low CPU power limits (they never bind while
browsing or playing video) and stopping `nvidia-persistenced`.

**The RTX already sleeps.** It sat in runtime D3 through every measurement,
video included, so Power Saver does not log you out to take it out of the
session. It watches instead: if the RTX wakes on battery — ~29 W at P0 — the
card says so, for how long, and what has it open.

**What it will not do:** change the refresh rate (hyprmoncfg owns it; the card
says when the panel is above 60 Hz), undo a brightness or profile change you
made on battery, or fight CachyOS's own audio power-save rule — which it did,
briefly, before it learned to only ever move that setting from off.

733 tests.

## [0.9.5] — 2026-10-10

### Corrections

**A charge-threshold banner nothing could clear.** Once the driver stopped
exposing `charge_control_end_threshold` (the EC stores a threshold and never
enforces it, DESIGN.md §3.2), the slider went with it and `apply()` learned to
skip a saved `charge_threshold`. `drift()` did not. A profile saved before
then still carried the threshold, `read_state()` reported it as missing, and
the comparison raised a "charge threshold does not match" banner after every
reboot, with no control left in the UI to resolve it. Both now ask the same
question — is the attribute there? — so a saved threshold is ignored where
the hardware has none and still compared where it does.

691 tests.

## [0.9.4] — 2026-10-08

### Corrections

**DKMS registered the module under the wrong name.** The version was
`1.0-hydroc16`. Arch's pacman DKMS hook recovers name and version from
`/usr/src/<name>-<version>` by splitting at the *last* hyphen, so on a kernel
upgrade it registered a second module, `uniwill-laptop-1.0`, version
`hydroc16`. The module still built and loaded, but nothing looking for
`uniwill-laptop` could see it: `doctor` reported "NOT DKMS-managed" and offered
a Repair nobody needed, and `install.sh` found nothing to remove, so the stray
registration survived reinstalls. And because its source stayed in `/usr/src`,
the hook re-created it on every upgrade, building source older than the repo's.

The version is now `1.0.hydroc16`. `install.sh` reads it from `dkms.conf`
instead of keeping a second copy, refuses a hyphenated one, removes every
`uniwill-laptop*` registration and its `/usr/src` tree before staging, and
stops on a failed `dkms add` instead of discarding the error.

**`dkms.conf` was never committed.** `uniwill-laptop/.gitignore` listed it, so
a fresh clone had none and `install.sh` stopped at the copy. Bundles only
worked because `make-bundle.sh` copied it from a working tree that happened to
have one.

**The module is built for every installed kernel, not only the running one.**
LTS and alternate-scheduler kernels previously had no module until the pacman
hook next ran for them. A failed build for another kernel is a warning; only
the running kernel's is fatal.

Existing installs: `sudo ./install.sh --module` clears the misnamed
registration.

688 tests.

## [0.9.3] — 2026-10-06

### Display colour modes

Control Center's **Standard · Gaming · Video · Read · Custom**, each mode
keeping its own brightness, colour temperature and R/G/B, editable and
resettable. On the System page, or `python3 -m hydroc.cli display MODE`.

**What Windows does**, decompiled from `GCUService.exe`: every mode is one
call that builds a per-channel gamma ramp —
`contrast · (x/256)^(1/γ) · 65535 + offset · 255` — and loads it with
`SetDeviceGammaRamp`. Brightness, R/G/B and temperature are additive offsets.
Standard and Gaming are both identity until edited; Video adds +10 brightness;
Read sets Blue to 0, an offset of half of full scale.

**Why it is not copied.** The gamma ramp is where Hyprland loads the factory
calibration added in 0.9.2 — the profile carries a `vcgt` curve and
`render:icc_vcgt_enabled` is on. A Windows-style mode would silently replace
it. Hyprland has a second stage, a per-output 3×3 colour matrix
(`hyprland_ctm_control_v1`, the one hyprsunset uses), so modes are matrices
here, applied on top of calibration.

A matrix scales; it cannot add. The translation keeps each mode's intent:

| | Windows | here |
|---|---|---|
| neutral white | 4200 (arbitrary) | 6500 K — the panel's calibrated D65 |
| R / G / B | offset, 128 neutral | gain `0.5 + v/256`, 128 = 1.0 |
| Read | Blue offset −128 | blue × 0.5 — the same half-scale cut |
| Video | brightness offset +10 | brightness × 1.04 |
| contrast, lifted blacks | ramp only | not offered rather than faked |

Temperature gains are relative to 6500 K and scaled so the largest is 1, so a
shift never brightens a channel and never clips.

**`hydroc-display`**, a user service. Hyprland resets the matrix when the
client holding it disconnects, so something has to keep running in the
session, and a Wayland connection belongs to the user, not root. It is a
stdlib-only Wayland client — the wire format is a 32-bit object id, a 16-bit
size and opcode, then 4-byte-aligned arguments — that holds the matrix on the
built-in panel, re-applies when the output comes back, and keeps its state in
`~/.config/hydroc/display.json`. The root daemon reaches it through a socket
in `$XDG_RUNTIME_DIR`, as it does the LPP sidecar.

Only one client may hold the matrix. A second is told `blocked` and ignored by
the compositor, so a running hyprsunset is reported, not fought.

Started from the Hyprland autostart, because `graphical-session.target` is not
activated by every Hyprland setup — it is not on the development machine. The
desktop app also starts it on launch.

688 tests.

## [0.9.2] — 2026-10-06

Two features the Windows app has and this one did not, both read out of the
Windows service itself rather than guessed at.

### The panel's factory colour calibration

Each unit's panel was measured at the factory, and the result sits on
Uniwill's server. Control Center's Display -> Color Management -> "Restore" is
nothing more than fetching it. Decompiled from `GCUService.exe`:

```
GET http://iccprofile.uniwill.com.tw/api/iccprofile/<PANEL>_<SERIAL>
GET http://iccprofile.uniwill.com.tw/api/iccprofile/<PANEL>_<MAC>
```

`PANEL` is the EDID ID as Windows writes it (`BOE0B87` for the
NE160QDM-NZA), `SERIAL` the SMBIOS system serial, `MAC` the first wired NIC.
On the development machine it returned the real thing: *NE160QDM-NZA #1
2024-09-26, D6500, gamma 2.2*, a 20 KB ICC 2.2 profile with a calibration
curve and matrix.

- `sudo python3 -m hydroc.cli icc fetch` — or **Get factory profile** on the
  System page. Root, because `product_serial` is mode 0400. The reply is
  checked to be a well-formed ICC display profile before anything is stored;
  an error page served with a 200 never becomes a monitor profile.
- `python3 -m hydroc.cli icc apply` — as yourself. Adds it to every saved
  **hyprmoncfg** profile containing this panel, and to the live rule, with a
  `.hydroc-bak` of every file touched first.
- `icc import FILE` takes a profile you already have, e.g. the `.icm` from a
  Windows install.

**Why not just append the rule.** hyprmoncfg's daemon regenerates the live
monitor file on every display change — it did so twice during development —
so a hand-added line is gone at the next hotplug. Its saved profiles carry ICC
per output and are re-read at every reconciliation, so that is where it goes.
A layout that is not a saved profile is rebuilt from live Hyprland state,
which reports no ICC: save it with `hyprmoncfg save NAME` and apply again.

### Lock keys

Control Center's "Num Lock" switch is not firmware. It reads
`GetKeyState(VK_NUMLOCK)` and synthesises one keypress if the state is wrong.
Caps Lock has no setting over there, only an OSD.

Here: **Leave alone / On / Off** for Num Lock and Caps Lock on the System page,
or `sudo python3 -m hydroc.cli locks num on`. On or Off sets it now and
becomes the default at boot, resume and every login. A compositor starting up
resets each keyboard, so the daemon watches logind for new graphical sessions
and applies twice, a few seconds in — and never again, so a Num Lock you press
yourself is never fought.

The press goes into the **built-in keyboard's own evdev node**. Hyprland keeps
a lock state per keyboard, so a virtual uinput keyboard (what `ydotool`
creates) would toggle only its own. Lock state is not drift: pressing Num Lock
never raises the banner.

### Corrections

**The keyboard's Num Lock LED is not that keyboard's state under Hyprland.**
The first version of the lock-keys code verified against the LED, saw it lit,
and saved a default without pressing anything — while Hyprland held the
built-in's Num Lock off. Hyprland drives every keyboard's LEDs from whichever
keyboard last became active. State is now read from Hyprland's IPC socket
where it runs, and the LED only as a fallback.

That also explains a long-standing complaint that Num Lock "randomly turns
off". Logged for an hour: when a Bluetooth keyboard reconnected with its own
Num Lock off, the built-in's LED went dark while Hyprland reported the
built-in's Num Lock **on** throughout. Three config reloads did not touch it.
The light was reporting a different keyboard. Setting Hyprland's
`input.numlock_by_default = true` makes keyboards that reconnect come up
agreeing.

673 tests.

## [0.9.1] — 2026-10-04

One evening with a battery that was not defective, and most of what this
project believed about charging turned out to be wrong.

### The charge threshold works

It had been called inert since the second day. It is not. Set to 60, charging
stopped at 3.93 V/cell; raised back to 80, it restarted within one 30-second
sample.

**Why a month of testing missed it.** There are two limits and charging stops
at whichever comes first: this threshold, and a fixed hold at about 4.175 V
per cell against a 4.450 V rating. The default is 80, and at 80 the voltage
ceiling arrives first, so the threshold never bites. Every test used the
default. Every result was locally correct and generalised past its evidence.

The control is back in the UI, with the three things that make it usable: it
does nothing above roughly 75, the number set will not match where charging
stops, and the reported percentage keeps climbing after the current reaches
zero.

### The pack holds 77% of its rating, measured twice

```
discharged out   4865 mAh    98% -> 2%
charged in       4950 mAh    2%  -> termination
agreement        98.3%
```

Two integrations in opposite directions, same session. Against a 6400 mAh
design figure. The ~23% difference is the voltage derating, which is real
protection and costs real runtime.

### The last stretch of every charge is fabricated

Caught twice in one evening. At real termination the current goes to zero,
the voltage starts relaxing downward, and the reported charge keeps climbing
in exact multiples of 64 mAh — one percent of the design figure. 640 mAh of
it in ninety seconds, with nothing flowing.

`BAT_REMAIN_CAPACITY` in the EC holds the same invented number, so it is not
the kernel driver and not ACPI. And the reported figure walks straight
through the threshold setting without the charge resuming, which settles that
the EC compares against its own state of charge rather than the number in
sysfs.

### Shining a light on it

- **A live coulomb counter.** `current_now` is the only independent
  measurement on the machine. The daemon integrates it and shows it beside
  what the OS claims, with the ratio between them. It refuses to invent: no
  ratio from one sample, nothing counted across a gap over 300 s, clean reset
  on direction change.
- **A banner** that appears only while the seam is open, saying in plain words
  that the battery is not charging and the number is still going up.
- **A volts-per-cell bar** scaled 3.00 V to the pack's 4.450 V rating with the
  ceiling marked at 4.175, so the 19% of the track that can never be reached
  is the protection, drawn to scale. It explains itself under load, because
  terminal voltage is not open-circuit voltage.

### Corrections

- The derating is **not** adaptive to wear. A 0-cycle pack produced the same
  16800 mV as a 9%-worn one. The adaptive story came from having only ever
  had a worn pack.
- The pack never reaches 16800 mV. It regulates at ~16700, and the
  contradiction had been sitting one line from the claim for weeks because
  one number was the register and the other was the pack.
- 9% wear over two years is normal calendar aging, not fast. Cycles were the
  wrong denominator.
- Temperature at `0x0502:0x0503` is little-endian. Labelled the other way, it
  read 188 °C.
- `battery_watch.py` appended 13 columns under an 11-column header, found
  while it was collecting the decisive measurement.

### The 118 firmware update was analysed and declined

The vendor's release note gives the whole change: a microcode bump to 0x136.
This machine already runs 0x137 from `intel-ucode`. Across nine BIOS
releases there is no CVE, no vulnerability fix and no ME update. The EC's
only change is "Support copilot long press".

Declining also keeps the option — `lowest_supported_fw_version` stays at 105
rather than being pinned to 108.

### Still open

- Whether the discharge below 5% was necessary, or whether setting the
  threshold below the ceiling was always sufficient. Tonight was the first
  time either had happened, and they are confounded.
- Whether the charging mode and the threshold interact. Every measurement so
  far was taken on Stationary.
- What drives the 34 mA current quantum, which appears in every charge on
  three packs across two months.

## [0.9.0] — 2026-10-02

The first tagged release: 94 commits over five weeks, and the last known-good
point before EC `1.18.00` and the stock BIOS `N.1.11ELU08` replace the
firmware this was built against.

Not 1.0, for one reason above all others — **it has only ever run on one
machine**. The installer refuses anything else on purpose, because an EC
register map is specific to a chassis and writing HYDROC-16 addresses
elsewhere could set anything at all.

### What it controls

- **Fan curves.** 16-point CPU and GPU tables through the EC's universal
  fan control, with split per-fan handling. Populate, then enable — never
  the reverse, because the tables ship empty and the enable bit ships clear,
  and setting the bit first hands the fans a curve reading zero at every
  temperature.
- **The machine's own performance modes.** Office, Balanced and Beast, as
  the EC runs them, with fan boost. The EC holds each mode's power limits
  and thermal margin; selecting one hands the machine to it and releases the
  custom-profile latch.
- **Custom profiles.** PL1, PL2 and PL4 behind the `0x0727` bit 6 latch —
  power-limit writes are accepted and silently ignored while it is clear.
- **GPU mode.** Dynamic, dGPU-only and iGPU-only, written to two non-volatile
  EFI variables. Two gates and a pre-flight that refuses when the machine
  would plausibly come back without a desktop.
- **Battery.** Charge profiles, charge threshold, cycle count read from the
  EC because sysfs reports zero.
- **Keyboard and chin bar RGB.** Per-key colours, firmware effects, reactive
  effects via `0x0741` bit 3, white balance.
- **The profile button**, cycling either the machine's modes or your presets.
- A loopback web UI, systemd units for boot and resume, and a DKMS module.

### What the reverse engineering established

- **The battery protection is voltage derating, not a percentage ceiling.**
  The EC holds 16800 mV against a 17800 mV pack rating — 4.200 V/cell,
  250 mV below maximum, the strictest step it has. Windows with Control
  Center behaves identically. The percentage ceiling the UI implies is in the
  firmware (`bank2:0xC88C`) and gated off: `0x07C3` reads `13`, and the code
  arms at `4`.
- Eluktronics support independently confirmed the behaviour, and a second
  owner has reported it. Tongfang/Uniwill do not share EC internals with
  their vendors, so this repository is the only account of the mechanism
  outside Uniwill.
- **Our EC is bit-for-bit Tongfang's `GMxIXxx` 12L build** — `117.ELUK` sums
  to exactly the checksum the vendor's own release notes quote. Every
  disassembly here was done against the authentic image.
- **EC 1.18 changes one thing**: "Support copilot long press". No battery,
  thermal or fan item, and all 44 register addresses the daemon writes are
  referenced identically in both builds.
- **`SPLIT_TABLES` is accurately named.** `0x07C5` bit 7 is one of three
  conditions — with `0x0741` bit 0 and `0x07C6` bit 2 — gating a path that
  handles the two fans independently rather than as one.
- **This keyboard is panel type 7**, which Control Center sends raw. The
  colour correction table belongs to types 21/22; applying it is what turned
  white purple.
- **The stock BIOS contains the entire Intel overclocking menu tree**,
  suppressed rather than absent. Prema Mod unhides it and authors none of it.
  Varstore offsets for the per-core voltage offsets are extracted and
  documented.

### Corrections

Recorded because a project that only lists its successes is not reporting,
and because each of these was believed and acted on first:

- `0x0741` bit 0 is `ENABLE_MANUAL_CTRL`, not a charging enable — it is the
  kernel driver's master switch, documented in a header that was in the
  repository the whole time.
- **Every fan curve this project wrote had rise and fall swapped.** The test
  helper shared the inversion, so round-trips confirmed themselves. Three
  separate copies carried it; the last was found by an outside review.
- ACPI replies were truncated at the last null rather than the first, so the
  tail of a previous reply survived as part of the next. Nine probe scripts
  reintroduced the same bug after the package was fixed.
- The bank stride is `0x8000`, not `0x10000`. The error produced the same
  file offset with the bank number halved, which made three independent
  analyses agree that working code was unreachable.
- `shadow_probe` was built on an address recorded as unmapped a month
  earlier. It now refuses before touching anything.
- Keyboard colour correction was defaulted off on the strength of a test that
  had never run: the UI never sent the flag.
- The Prema BIOS *is* enforcing Secure Boot. The opposite was inferred from a
  file having no signature, which was never checked.

### Safety

- Every EC write is read back, because `ECRW` reports success for writes the
  EC ignores.
- 6 ms between EC accesses. Starving it stopped the fans at 0 rpm once.
- The fan tachometer registers are never read through ACPI.
- Fan curves are validated before writing: duty floor, monotonic duty and
  temperature, hysteresis, and no zero duty at temperature.
- An unreadable sysfs value is `None`, never `0` — 0 rpm and 0 mA are real
  readings here.
- The daemon refuses cross-origin POSTs. It runs as root and writes
  non-volatile firmware; loopback is not an access control.
- The installer refuses any chassis that is not a HYDROC-16, with a
  deliberate, visible override for a machine whose DMI has been cleared by a
  firmware flash.

### Infrastructure

- 600 tests, stdlib `unittest`, no hardware required.
- CI on Python 3.10 through 3.14, plus shellcheck and a job that refuses
  tracked vendor firmware — a 58 MB BIOS package once sat unignored in this
  tree because the pattern expected a three-digit version.
- Curve reads are cached, so a poll no longer spends two seconds re-reading a
  table that cannot have changed; mode switching writes only the bytes that
  differ, which took it from 15 seconds to about one.

### Known limitations

- **One machine.** No second HYDROC-16 has ever run this.
- The charge threshold control sets a register the EC stores and does not
  enforce. This is the hardware's behaviour, documented rather than hidden.
- Features Control Center has and this does not: boot animation, keyboard
  idle timeout, night mode, separate AC and battery brightness, backlight
  keys, battery-percentage and music-reactive effects.
- Fan boost is settable only while one of the machine's own modes is active.
