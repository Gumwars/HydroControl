# HydroControl

[![CI](https://github.com/Gumwars/HydroControl/actions/workflows/ci.yml/badge.svg)](https://github.com/Gumwars/HydroControl/actions/workflows/ci.yml)

A Linux replacement for the Eluktronics Control Center, for the **HYDROC-16 G1**
(i9-14900HX / RTX 4090). Fans, temperatures, CPU power limits, GPU cTGP,
battery charging policy, keyboard and chin bar RGB — in a browser UI backed by a
small privileged daemon.

> **v0.9.12 — beta.** This writes to your laptop's embedded controller. Read
> [Safety](#safety) before you start. It is validated on **one** machine model
> and the installer refuses to run on anything else, by design.

---

## What works

| | |
|---|---|
| **Fans & temperatures** | live readings, CPU and GPU, with duty cycle |
| **CPU power limits** | PL1 / PL2 / PL4, verified accurate to the watt |
| **Performance presets** | Office · Balanced · Performance, cycled by the profile button |
| **GPU cTGP offset** | watts on top of base TGP |
| **Battery charging modes** | Stationary · Balanced · Long Haul |
| **Keyboard RGB** | 9 effects, per-key colour across all 101 keys, save to onboard flash |
| **Chin bar** | static, breathing, wave, clash, catchup — colour and speed where the effect supports it, restored at boot |
| **LPP cooling dock** | fan duty and pump mode over Bluetooth LE, re-applied on reconnect — verified |
| **Fan curves** | your own curve driven by the EC's own tables — CPU and GPU independently, with hysteresis |
| **Graphics mode** | Dynamic · dGPU only · iGPU only — a real firmware switch, applied at the next reboot |
| **Platform toggles** | Fn lock, Super key, touchpad hotkey, AC auto-boot, USB powershare |
| **Factory colour profile** | your panel's own factory calibration, fetched as Control Center does and applied through hyprmoncfg — see [below](#factory-colour-profile) |
| **Display colour modes** | Standard · Gaming · Video · Read · Custom, on top of the factory calibration — see [below](#display-colour-modes) |
| **Lock keys** | Num Lock and Caps Lock on the built-in keyboard: set now, restored at boot, resume and login |

**Not yet:** battery calibration, display refresh-rate switching and the cooling
dock's auto mode, all of which the Windows app has. Also not yet: switching to
iGPU-only *without* a reboot — the firmware path always needs one, but there is
an ACPI method that ejects the dGPU at runtime that nothing here uses.

The profile button beside the power key cycles the presets, but only when the
BIOS has it set to performance modes rather than fan profiles. It works by
listening for the key event the firmware emits; the EC has no performance modes
of its own, so the presets are power-limit bundles and the profile LED stays
white throughout. See [DESIGN.md](DESIGN.md) §3.7.

---

## Requirements

- An **Eluktronics HYDROC-16 G1**. The installer checks DMI and stops otherwise.
- A recent kernel (≥ 6.10) with matching headers
- `base-devel`, `python3` ≥ 3.10
- `acpi_call-dkms` — how the daemon reaches the EC
- `pipx` + `ite8291r3-ctl` — for keyboard RGB. `./install.sh --check` flags it if
  missing; install it **globally** with `sudo pipx install --global ite8291r3-ctl`.
  The daemon runs as root and will not load a copy from your home. Versions **0.3 and 0.4**
  both work; `doctor` prints which one you have
- `bleak` — only if you own the **LPP cooling dock**. Optional; without it
  everything else works and the dock section simply does not appear

On CachyOS / Arch:

```bash
paru -S base-devel acpi_call-dkms python pipx linux-cachyos-headers
sudo pipx install ite8291r3-ctl
```

---

## Install

```bash
git clone <repo> HydroControl && cd HydroControl
./install.sh --check      # verify prerequisites, change nothing
sudo ./install.sh         # build + install
```

The installer builds the patched `uniwill-laptop` kernel module (stock Linux has
no DMI entry for this laptop, so the driver never binds), sets it to load at
boot, and installs two systemd units that re-apply EC settings after every power
cycle and resume.

**Root never runs your checkout.** The installer copies the files git tracks to
`/opt/hydrocontrol`, owned by root and writable by nobody else, and every root
service and the `hydrocontrol` launcher run from there. A checkout in your home
can be changed by anything running as you; if root ran it, that would be a way
from your account to root at the next restart. Untracked files (probe dumps,
firmware, symlinks) are never copied.

### Updating

```bash
git pull && sudo ./install.sh
```

That one command is the whole update: it replaces `/opt/hydrocontrol` with the
new tree, rewrites the units, rebuilds the module and restarts the daemon if it
was running. Editing the checkout changes nothing until you run it again, and
a new file needs a `git add` before it is deployed.

If you followed the v0.9.9 note and added
`/etc/systemd/system/hydroc-*.service.d/90-hardening.conf` drop-ins pointing the
units at `/opt/hydrocontrol`, they agree with what the installer now writes and
can stay or go; the installer says so if one points anywhere else.

Then launch **HydroControl** from your application menu, or:

```bash
hydrocontrol
```

The desktop app is a window around the same UI. It starts the privileged daemon
for you through a normal authentication dialog, so there is no terminal to keep
open. If GTK4 / WebKitGTK are not installed the installer skips it and you can
still run the daemon and use a browser:

```bash
sudo systemctl start hydroc-server
```

and open **http://127.0.0.1:8781**.

It binds to loopback only — nothing is exposed to your network. Opened in a
plain browser the page is **read-only**: every change needs the token in
`/run/hydroc/token`, which only root and the user at the keyboard can read, and
the HydroControl window passes it for you. Scripts send it as a header:

```bash
curl -H "X-HydroControl-Token: $(cat /run/hydroc/token)" -X POST ...
```

---

## Why it needs root, and why there's a daemon

Two things are unavoidable on this hardware:

**Root.** EC access goes through `/proc/acpi/call`, and the keyboard needs raw
USB. Neither is available unprivileged. The daemon holds root; the UI in your
browser does not.

**A daemon.** The EC keeps the charging profile, the custom-profile latch, and
the CPU power limits in **volatile memory**. They revert to factory defaults on
every power cycle. Windows solves this with a background service; so do we.
Without it, nothing you configure survives a reboot.

This is why the UI shows a drift banner after booting: it reads *actual hardware
state* rather than trusting a saved preference, and tells you when the two
disagree. **"Re-apply" pushes your saved settings back.**

---

## Something's wrong

**The app tells you.** When a check fails — most often after a kernel or system
update — a banner appears at the top of the UI naming what broke, why, and what
fixes it. If it is the kernel module, there is a **Repair** button that rebuilds
and reloads it in place. You should not need to know that a system update means
re-running the installer.

The same diagnosis is available from the terminal:

```bash
sudo python3 -m hydroc.cli doctor
```

### "hwmon is down" / most controls missing

The kernel module isn't loaded. Most often a **kernel update** — the module is
built against one kernel version and rejected by the next:

```bash
sudo ./install.sh --module
```

That rebuilds and reinstalls it — the **Repair** button in the UI does the same
thing. With DKMS this should not recur, since the module rebuilds itself on
kernel updates. If it keeps happening, `doctor` will report the driver as "NOT
DKMS-managed", and Repair registers it properly.

### CPU power sliders greyed out

Custom profile mode isn't armed. Toggle it at the top of **Performance** — EC
register `0x0727` bit 6. Without it, power-limit writes are accepted and
silently ignored by the firmware. The profile LED beside the power button turns
white when it's on.

### Keyboard RGB unavailable

`doctor` names the actual reason — read what it says beside the check rather
than guessing, because the three causes need different fixes:

```bash
sudo python3 -m hydroc.cli doctor
```

**"ite8291r3_ctl not installed"** — install it *as the user who runs the
daemon*. Under `sudo` the library is found via `SUDO_USER`'s home, so installing
it as root only will not help:

```bash
pipx install ite8291r3-ctl
```

**"ITE keyboard (048d:600b) not found on the USB bus"** — confirm the device is
actually there. If `lsusb` lists it and this still fails, that is a bug worth
reporting:

```bash
lsusb | grep -i 048d
```

**"...has no attribute 'usb_channel'" or "an API this build does not know how to
drive"** — `ite8291r3-ctl` changed its API between releases. 0.3 and 0.4 are both
supported; anything newer may not be. `doctor` prints the version beside the
keyboard check. Report it, and pin a known-good release meanwhile:

```bash
pipx install --force ite8291r3-ctl==0.4
```

**Colours apply but revert, or writes fail intermittently** — something else is
holding the device. One owner per device:

```bash
systemctl status kbctrld     # stop it if running
```

### The UI looks stale after an update

Hard-reload the page: `Ctrl+Shift+R`.

---

## Diagnostic scripts

Two standalone scripts ship alongside the app. Neither is needed for normal use
— they exist so you can answer hardware questions on *your* machine instead of
trusting what was observed on the development one. Both write only to the chin
bar, and the chin bar is volatile: a full power cycle clears anything they do.

### Chin bar effects — what this bar actually runs

The chin bar controller (ITE 8233, `048d:7001`) has no published effect
support: `tuxedo-drivers` implements static for it and returns `-ENOSYS` for
everything else. Every mode this app offers was confirmed by running each one
twice, red then blue, and recording whether it animated and whether the colour
followed:

```
  static     static,   colour follows palette
  breathing  animated, colour follows palette
  wave       animated, colour IGNORED
  clash      animated, colour follows palette
  catchup    animated, colour IGNORED
```

Flash was ruled out — it switches the bar off at every colour source and
direction byte. Breathing only animates when driven from the 8-entry colour
list, not from a single palette slot, which is why it is driven that way.

The probe that established this (`lb_mode_probe.py`, with a `--variants` pass
for modes that misbehaved) was retired once the protocol moved into
`kbctrl/hardware.py`. It is in git history if you want to re-run it on another
machine; a bar that disagrees with the table above would be a firmware
difference worth reporting.

### `compat_probe.py` — is a different Uniwill laptop close enough?

The installer refuses to run on anything but a HYDROC-16 G1, and it should:
EC register layouts differ between chassis, and the same address that sets a
power limit here could mean something else on another board.

"Refuses to install" is not the same as "cannot work", though. Other
Uniwill/Tongfang machines share the EC and the ACPI accessors — the kernel
driver's own DMI table already covers TUXEDO, Schenker, Machenike and AiStone
boards. This gathers the evidence to decide, without writing anything.

On a working HYDROC-16, make a reference:

```bash
sudo python3 compat_probe.py --save hydroc16.json
```

On the other machine, compare:

```bash
sudo python3 compat_probe.py --compare hydroc16.json
```

It needs only `acpi_call` — not the kernel module, and not an install. It
**never writes**, and it skips the fan tachometer registers, which are the one
read known to stall this EC. It reports the DMI identity, whether the ACPI
accessors answer at all, `PROJECT_ID`, the EC ROM ID, and the capability bytes,
then says whether the layouts look like the same family.

A good result is a reason to investigate further and add the board to the DMI
allowlist deliberately. It is **not** a reason to bypass the guard.

### `lb_set_color.py` — set the chin bar from a script

A minimal one-shot setter with no dependencies on the rest of the app — useful
for confirming the bar responds at all without starting the daemon, and for
driving it from your own scripts:

```bash
sudo python3 lb_set_color.py FF8800          # solid colour
sudo python3 lb_set_color.py FF8800 40       # solid colour, brightness 40/100
sudo python3 lb_set_color.py --breathe 5 100 8CBF73   # speed, brightness, colour
sudo python3 lb_set_color.py --off
sudo python3 lb_set_color.py --test          # walk through colours interactively
```

---

## GPU mode — iGPU / dGPU / Dynamic

Set this from **System → Graphics mode** in the app, or in the BIOS. Both write
the same two firmware variables, and either way the BIOS applies the change at
the next boot — **a reboot is always required**. There is a command-line
equivalent too:

```bash
sudo python3 gpu_mode.py              # show the current mode
sudo python3 gpu_mode.py --set dynamic
```

Three modes:

| Mode | What actually happens |
|---|---|
| **Dynamic** (default) | Both GPUs present. Panel on the Intel iGPU, the RTX renders and hands frames over. External outputs work. Best battery. |
| **dGPU only** | Panel routed to the RTX. **The Intel GPU disappears from the PCI bus entirely** — no PRIME, no Intel VAAPI, and the RTX drives your desktop at idle. External displays still work. Best latency and performance, worst battery. |
| **iGPU only** | RTX removed. **External displays stop working** — on this chassis they are wired to the discrete GPU. Longest battery life. |

> [!WARNING]
> **iGPU-only can leave you without a desktop, and the only way back is the BIOS.**
> Reported on a LUKS-encrypted machine: the root filesystem decrypted, then no
> session ever started. If your system has been configured to expect the
> discrete GPU — an `/etc/X11/xorg.conf` pinning a `BusID`, which **EnvyControl
> writes**, or environment variables naming `nvidia` or a specific
> `/dev/dri/card*` — those stop being true the moment the dGPU leaves the bus.
>
> The app now checks for this before writing and lists what it finds. From the
> command line there are two gates, for two different mistakes:
> `sudo python3 gpu_mode.py --set igpu` asks you to type the mode name before
> it writes anything — pass `--yes` to skip that — and refuses outright unless
> you also pass `--accept-risks` when the pre-flight found something.
>
> **Recovery: enter the BIOS setup at power-on and set the graphics mode back
> there.** The BIOS writes the same two variables and needs no working Linux.
>
> Switching from **dGPU-only** is the riskiest jump, because the Intel GPU is
> off the PCI bus entirely — nothing can verify it works first. Go via
> **Dynamic**, reboot, confirm the desktop comes up on Intel, then switch.

**One side effect worth knowing about before you pick dGPU only.** With the
iGPU off the bus, NVIDIA is the only GPU anything can render on, and WebKitGTK's
frame sharing is unreliable there — application windows built on it, this one
included, can dissolve into horizontal streaks after a few minutes and need
reopening. HydroControl detects that case and works around it for its own
window, so you should not see it here; other GTK/WebKit apps on your desktop
may still be affected.

**This is a real hardware switch, not a software preference.** It is worth being
clear about the difference, because it is easy to conflate: `envycontrol` and
similar tools change which GPU the graphics stack *renders* on. They cannot move
the display mux or remove a GPU from the bus, on this or any laptop. Selecting
iGPU-only here genuinely powers down the discrete GPU, which is why the battery
saving should be larger than any software-only approach — though nobody has yet
put a number on it, and it would be worth measuring rather than assuming.

**Where it lives.** The mode is a single byte, mirrored in two EFI variables, and
the BIOS applies it at POST:

| Mode | `UniWillVariable[0x62]` | `TpvSetup[0x01]` |
|---|---|---|
| iGPU only | `0x01` | `0x01` |
| dGPU only | `0x02` | `0x02` |
| Dynamic | `0x04` | `0x04` |

The mode is applied at POST, so a reboot is required however you set it,
including from Windows, where Control Center writes these same variables and
asks you to restart. The firmware does carry NVIDIA's display-switching table,
which a Windows tool can use for Advanced Optimus, but NVIDIA's Linux driver has
no live switching, so on Linux the reboot is the only way. See [DESIGN.md](DESIGN.md) §7.7 for how this was
established (read-only, by diffing every EFI variable across the three modes).

**This is a firmware setting, and that makes it different.** Everything else this
application touches lives in volatile EC RAM, where a full power cycle restores
factory defaults. EFI variables are not volatile: a power cycle will not undo a
GPU mode change. Changing it back — from the app or from the BIOS — will.

It is not, however, a hack. The Windows Control Center writes these same two
variables from userspace and then asks you to restart; that is what its
"restart required" warning is. Doing it from Linux is the same mechanism, not a
workaround for a missing one.

The app only ever writes the three values the firmware itself produced, refuses
to act if the two variables disagree or hold anything it does not recognise, and
backs both up before writing. It asks for confirmation because the change
outlives a power cycle, not because it is unsafe.

---

## Factory colour profile

Every panel was measured at the factory and its ICC profile is held on
Uniwill's server, looked up by your machine's serial number. Control Center's
Color Management "Restore" fetches it; so does this:

```bash
sudo python3 -m hydroc.cli icc fetch     # or "Get factory profile" in System
python3 -m hydroc.cli icc apply          # as yourself, not root
```

Fetching sends your serial number and panel model to
`iccprofile.uniwill.com.tw`, over plain HTTP — the only way that server
answers, and exactly what the Windows app does. The profile is stored in
`/var/lib/hydroc/icc/`.

`icc apply` is for **Hyprland with hyprmoncfg**: it adds the profile to every
saved hyprmoncfg profile that includes the built-in panel, and to the current
rule, backing up each file as `*.hydroc-bak`. hyprmoncfg regenerates the live
file on every display change, so a layout that is not saved as a profile loses
the line at the next hotplug — `hyprmoncfg save NAME`, then apply again.

Without hyprmoncfg, add `icc = "/var/lib/hydroc/icc/<panel>-factory.icc"` to
the panel's monitor rule yourself (`icc status` prints the exact line). On
GNOME or KDE, import the file in the colour settings.

---

## Display colour modes

Control Center's Standard / Gaming / Video / Read / Custom, each with its own
brightness, colour temperature and R/G/B. Pick one on the **System** page, or:

```bash
python3 -m hydroc.cli display read
python3 -m hydroc.cli display custom temperature=5000 blue=110
python3 -m hydroc.cli display custom reset
```

**Hyprland only.** Windows writes these into the display's gamma ramp — which
is exactly where Hyprland loads the factory calibration above, so copying it
would throw the calibration away. These use Hyprland's colour matrix instead,
applied on top. A matrix scales channels, so Windows' contrast slider and
Video's lifted blacks are not offered; 6500 K, the panel's calibrated white
point, is neutral.

Hyprland resets the matrix when the program holding it exits, so a small
service runs in your session. `install.sh` installs it as a user unit; start
it from your Hyprland autostart:

```lua
hl.exec_cmd("sh -c 'systemctl --user import-environment WAYLAND_DISPLAY XDG_RUNTIME_DIR && systemctl --user start hydroc-display'")
```

The desktop app also starts it when it opens. Only one program can hold the
colour matrix — if **hyprsunset** is running, the card says so; stop one.
Settings are saved per user in `~/.config/hydroc/display.json`.

---

## Safety

**EC settings are volatile.** Everything this writes lives in EC RAM and clears
on a full power cycle. If you get the machine into a state you don't like,
**shut down fully and boot again** — the EC returns to factory defaults. That is
a genuinely good safety property and worth remembering.

**The one exception is graphics mode.** It lives in EFI variables, which are
non-volatile — a power cycle will not undo a change there, unlike everything
else here. The app can write it, behind a confirmation, using only values the
firmware itself produced; changing it back from the app or the BIOS is what
undoes it.

**The model guard is not decoration.** EC register layouts differ between
chassis. The same address that sets a power limit here could mean something else
entirely on another board. Don't bypass the DMI check.

**Power limits are bounded.** PL1/PL2 are clamped to 15–125 W and PL4 to 250 W.
Below about 25 W the machine is usable but sluggish; the UI warns you.

**Writes are verified.** Every EC write is read back and confirmed. The firmware
accepts some writes it then ignores — the daemon catches that and reports a
failure rather than claiming success.

---

## The LPP cooling dock

If you have the Eluktronics **LPP** (Liquid Propulsion Package) external liquid
cooler, HydroControl can drive its fan and pump. It is a Bluetooth LE device,
not part of the laptop, so it is handled by a separate small daemon and is
entirely optional — the UI shows a **Cooling dock** section only when that
daemon is running.

```bash
sudo pacman -S python-bleak                    # must be importable BY ROOT
sudo systemctl enable --now hydroc-lpp
```

Already using LibreLPP? Your settings migrate as a file copy — `hydroc-lpp`
reads its `state.json` format directly:

```bash
sudo install -Dm644 ~/.config/lpp/state.json /etc/hydroc/lpp.json
```

**One owner per device.** If you already run [LibreLPP](https://github.com/Sebastian-Alexis/LibreLPP),
stop it first — two processes cannot hold the same BLE connection:

```bash
systemctl --user disable --now lpp-daemon
```

**Disable it, do not just stop it.** If both are enabled they will race for the
BLE connection at every boot, and which one wins is a coin toss.

The dock forgets its settings when it loses power, the same way the EC does, so
`hydroc-lpp` saves what you set and re-sends it on every reconnect. Bluetooth
writes here are unacknowledged, so the values shown are what was *sent* — the
dock reports nothing back that we know how to read yet.

Not finding the dock? It must be powered on and in range. To target it by
address instead of by name:

```bash
bluetoothctl devices                  # find its MAC
sudo systemctl edit hydroc-lpp        # add: Environment=HYDROC_LPP_MAC=XX:XX:...
```

---

## Licence

**MIT** — see [LICENSE](LICENSE). Use it, fork it, ship it; keep the copyright
and permission notice with any substantial portion you redistribute.

One carve-out: **`uniwill-laptop/` is GPL-2.0-or-later** and cannot be
relicensed, because it derives from TUXEDO Computers' `tuxedo-drivers`. That is
a one-way boundary — MIT code may be used inside a GPL work, but nothing may be
copied out of `uniwill-laptop/` into `hydroc/` or `kbctrl/`.

`ite8291r3-ctl` and `acpi_call` are GPL-2.0 and are installed separately by you;
they are not redistributed here.

The LPP Bluetooth protocol was established by
[LibreLPP](https://github.com/Sebastian-Alexis/LibreLPP) (MIT, Copyright (c)
2024 sra). Our implementation is written against those protocol facts rather
than copied from that code, but the knowledge is theirs — see
[DESIGN.md](DESIGN.md) §3.5.

Hardware details throughout — register addresses, packet layouts, bit
assignments — are facts about the machine and carry no licence. Where they came
from a published driver, that driver is credited in [DESIGN.md](DESIGN.md).

---

## Feedback

Useful things to include:

```bash
sudo python3 -m hydroc.cli doctor
sudo python3 -m hydroc.cli state --json
uname -r
```

Plus what you expected versus what happened. If a control did nothing, the
server's terminal output matters — it logs the per-setting result of every
apply. For anything involving the chin bar, include the table from
the chin bar effect table under [Diagnostic scripts](#diagnostic-scripts).

Particularly interested in:

- Whether the **charging modes** do anything observable. On the development
  machine none of them visibly caps charging, and we don't know why. Long-run
  battery observations are genuinely valuable.
- Whether **PL2/PL4** behave as expected under sustained load.
- Anything that differs from the development machine — same model, but firmware
  revisions vary.
