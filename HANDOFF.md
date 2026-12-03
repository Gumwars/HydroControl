# HydroControl — handoff

Linux replacement for the Eluktronics Control Center on an **Eluktronics
HYDROC-16 G1** (Uniwill/Tongfang chassis, i9-14900HX + RTX 4090, EC firmware
`117.ELUK`, `PROJECT_ID` `0x19`). Reverse-engineered from Linux — no Windows
install was ever needed, though the Windows app's own files in `hydroc-driver/`
have since answered several questions for free.

**State:** working, in beta with two external testers on identical hardware, and
one enquiry from a Prometheus G2 (sibling Uniwill chassis — see `compat_probe.py`).
Fans, temps, CPU power limits, GPU cTGP, battery policy, keyboard and chin bar
RGB, performance presets and the LPP cooling dock all functional. **MIT
licensed** (see the GPL carve-out below). A browser UI *and* a GTK4 desktop app
on one privileged Python daemon. Tester bundle is built by `make-bundle.sh`
(~136 KB; excludes ~830 MB of Windows reference material in `hydroc-driver/`).

---

## Orient yourself in two minutes

```bash
cd /home/gumwars/HydroControl
sudo python3 -m hydroc.cli doctor      # every prerequisite, with fixes
hydrocontrol                           # desktop app (or: sudo python3 -m hydroc.server)
```

Read in this order: **`DESIGN.md`** (architecture, corrections, dead ends) →
this file → the code. `OPENDESIGN.md` is the frontend brief;
`KEYBOARD_LAYOUT.md` is the keyboard geometry spec.

---

## The seven things that matter most

Everything else is derivable. These are not.

### 1. `0x0741` bit 0 is the master switch, and it sits ABOVE the TDP latch

`ENABLE_MANUAL_CTRL`. `uniwill-acpi.c` sets it in `uniwill_ec_init()` and
**clears it when the module unloads**. With it clear:

* `0x0727` bit 6 still reads **armed**
* power-limit writes are still **accepted**, and `write_verify` still **passes**
* and the EC ignores all of it and runs its own 75/75/250 defaults

Every indicator this project has says healthy. Anything that unloads the module
clears it — `install.sh --module`, a DKMS rebuild, a stray `modprobe -r`. The
fix is reloading the driver, which `doctor` now checks for and offers as a
**Repair**. See DESIGN.md §4.1. This cost a whole session and produced a handoff
blaming the wrong register.

### 2. The EC has two windows and only one is writable

Both reached through `\_SB.INOU.ECRR` / `ECRW` (MMIO at `0xFE410000`), via
`acpi_call`.

| Window | Purpose |
|---|---|
| `0x07xx` | **settings** — the write side |
| `0x04xx` (ECXP, base + 0x400) | **live readback** — writes accepted and silently discarded |

`ECRW` reports success for writes that do nothing. Every write is read back —
`hydroc/ec.py::write_verify`.

**But `write_verify` proves a register *took* a value, not that it *survived*.**
It reads back after 50 ms; the EC can zero a register later on its own schedule
and the check will have already passed. Drift detection is what catches that.

### 3. The EC needs 6 ms between accesses

`uniwill-acpi.c` sleeps `usleep_range(6000, 12000)` after every `ECRR`/`ECRW`
because the OEM software does. `EC._call` enforces it class-wide. Going faster
has stopped the fans. Bulk scans are still the hazard: 512 reads is 3 s of solid
EC traffic, a full dump 25 s — never under load. See DESIGN.md §4.2.

### 4. CPU power limits: a latch, a half scale, and a quantiser

```
0x0727 bit 6   custom-profile latch — TDP writes are ignored without it
0x0727 bit 7   "double PL4" — set on this machine
0x0783 PL1     sustained  (watts, 0 = firmware default)
0x0784 PL2     boost
0x0785 PL4     peak — HALF SCALE when 0x0727 bit 7 is set
0x046A/B/E/F   the LIVE mirror — PL4 is half-scale HERE TOO
```

Half-scale storage means **odd watts do not exist**: ask for 125 and the
register holds 62, reads back 124, and the profile disagrees with the hardware
forever. `Hardware.normalize()` snaps intent before writing, comparing *and*
persisting. Verified to the watt against the RAPL **energy counter** — the RAPL
limit fields report 205 W regardless, because the EC enforces outside the MSR
path.

### 5. Almost nothing persists — that is why a daemon exists

The charging profile (`0x07A6`), the `0x0727` latch, the power limits and the
chin bar all live in volatile RAM and revert on **every power cycle**.
`hydroc-apply.service` and `hydroc-resume.service` are our `UniwillService`.

Useful safety consequence: **a full power cycle always restores factory
defaults.** Nothing this app writes can be permanently wedged.

**Corrected 2026-09-30:** the claim "no code path here has ever written flash"
was wrong. Byte 7 of the `08h`/`14h`/`1Ah` HID packets is `save`, and `save=1`
writes the device's flash -- Control Center's own layout, read off the service.
`lb_off()` sent `1A 00 00 00 00 00 00 01` on **every** chin-bar off, and the
probe scripts' "commit" sent `1A 00 01 04 00 00 00 01`, which additionally
saved a 4-unit idle timeout. Harmless in effect but a flash write per call,
and a saved idle timeout is the first thing to suspect if a bar or keyboard
ever goes dark by itself.

All of them now send `save=0`, and `tests/test_no_flash_writes.py` keeps it
that way. Deliberate "save to onboard flash" from the keyboard UI is the one
place `save=1` belongs.

### 6. Intent and state are different things

The profile is *intent*; the hardware is *state*. Drift = hardware changed
underneath you. A user changing a control is **new intent** and must be written
to the profile too — `/api/apply` takes `persist`: true for control changes,
**false for Re-apply**.

When drift reports something, that is drift **working**. Twice now it has been
read as the bug rather than the diagnosis.

### 7. Resolve by identity, never by index

| Surface | Resolve by |
|---|---|
| Chin bar | hidraw whose `uevent` contains `0000048D:00007001` |
| Keyboard | USB VID/PID `048d:600b` (in **no** released `ite8291r3-ctl`) |
| Fans/temps | hwmon whose `name` reads `uniwill` |
| Profile button | input device named `Uniwill WMI hotkeys` |
| LPP dock | BLE name contains `CoolingSystem` |

A hardcoded `/dev/hidraw1` or `event26` is the likeliest cause of any "works
sometimes" bug.

---

## Layout

```
hydroc/            the application
  ec.py            EC access — 6 ms pacing, verified writes, thread-serialised
  hardware.py      settings surface: read_state / normalize / apply / drift
  fancurve.py      EC fan-curve tables; populate-then-enable enforced in code
  presets.py       Office / Balanced / Performance, matched against live state
  hotkeys.py       KEY_F14 listener — the physical profile button
  rgb.py           visual key id -> matrix bridge; chin bar modes
  colorprofile.py  factory ICC: fetch (root), store, apply via hyprmoncfg (user)
  lockkeys.py      Num/Caps Lock on the built-in keyboard; state from Hyprland IPC
  displaymode.py   display colour modes as a 3x3 matrix -- pure
  displayd.py      user-session Wayland client holding Hyprland's CTM
  lpp.py           LPP dock protocol (pure, no transport)
  lppd.py          LPP sidecar daemon — BLE, Unix socket at /run/hydroc/lpp.sock
  deps.py          "can the ROOT daemon import this?" — one answer, three-valued
  kmod.py          refuses a module unload with no file to load back
  cli.py           status · state · telemetry · drift · apply · doctor
  server.py        loopback HTTP bridge, /api/*
  desktop.py       GTK4 + WebKitGTK window; pkexec to start the daemon
  ui/index.html    the app — no build step, no dependencies
  systemd/         apply · resume · server · lpp units (@INSTALL_DIR@ templated)

tests/             unittest suite — pure logic, no hardware, no dependencies
kbctrl/            RGB transports (ITE 8291 libusb, ITE 8233 hidraw)
uniwill-laptop/    patched kernel module — GPL-2.0-or-later, do NOT copy out
hydroc-driver/     Windows reference material (~830 MB, excluded from bundles)
```

**Probes** (`compat_probe.py`, `ec_state_capture.py`, `lb_mode_probe.py`,
`profile_button_probe.py`, `perfmode_listen.py`, `fan_*.py`,
`charge_path_probe.py`) are read-only or restore-on-exit unless their docstring
says otherwise. Read the docstring.

Only the safe subset ships in the tester bundle (`compat_probe.py`,
`ec_state_capture.py`, `charge_path_probe.py`, `lb_mode_probe.py`,
`lb_set_color.py`). The rest are checkout-only on purpose — `fan_write_probe.py`
arms a latch that needs a power cycle to undo, and that does not belong in a
stranger's hands.

**Optional matugen palette.** `matugen/hydrocontrol.css` is a template; matugen
renders it to `~/.config/hydroc/palette.css` and `hydroc/desktop.py` injects it
into the WebView, re-injecting when the file changes so a wallpaper switch lands
without a restart. Absent, the built-in palette stands and nothing degrades.

Three things worth knowing before touching it. It is **desktop-only on purpose**:
the app runs as the user, so `$HOME` resolves correctly there — the daemon runs
as root under systemd and must never read that path (§4.4). **Status colours are
never generated** — `--color-warn`, `--color-danger`, `--color-info` stay fixed,
because a wallpaper must not decide what "danger" looks like on a panel whose
controls can overheat a machine. And **Material You's dark-mode roles run
opposite to the app's naming**: `primary_container` is dark while
`on_primary_container` is light, so mapping by name rather than by lightness
inverts the ramp and renders every light accent tint nearly black. Map by
lightness, and render the template before believing it.

**Superseded — do not run:** `lb_output_probe.py`, `lb_effect_probe.py`,
`lb_effect_sweep2.py`, `charge_mode_probe.sh`, `chinbar_test.py`.

---

## Licensing

**MIT**, except `uniwill-laptop/` which is **GPL-2.0-or-later** (derived from
tuxedo-drivers). One-way boundary: MIT may go into GPL, nothing comes out of
`uniwill-laptop/` into `hydroc/` or `kbctrl/`. `ite8291r3-ctl` and `acpi_call`
are GPL-2.0 and installed separately, not redistributed.

Vendor data in `hydroc-driver/` does **not** become MIT by being copied. Use it
as reference; derive our own values.

---

## Traps

**iGPU-only can leave a machine with no desktop, recoverable only from the
BIOS -- `hydroc/gpumode.py`, `preflight()`.** Reported 2026-09-10 on a
LUKS-encrypted root: decryption succeeded, then no session started; switching to
dGPU in the BIOS fixed it. This is the worst failure the project can produce,
because we write the setting and the consequence lands one reboot later on a
black screen with no Linux to fix it from.

Found on the affected machine: `/etc/X11/xorg.conf` generated by **EnvyControl**
pinning `BusID "PCI:1:0:0"` -- an address with no device once the dGPU leaves the
bus -- plus `nvidia-drm.modeset=1` on the kernel command line and in
`/etc/modprobe.d/nvidia.conf`. The exact mechanism was not proven: doing so means
deliberately re-breaking a machine, and the plausible candidates (a wlroots
greeter finding no usable device, plymouth holding the VT after early KMS failed
against an initramfs built by `autodetect` for the *other* GPU) were not worth
that. What is certain is that the system was configured to expect a GPU the
firmware was about to remove.

`preflight()` now reports those pins before the write, `set_mode()` refuses
without `acknowledge_risks=True`, the CLI needs `--accept-risks`, and the UI puts
them behind a checkbox. It is advisory by design: heuristics over other people's
config files, and a false positive that gates a legitimate change teaches people
to click through the next one.

The check that is not a heuristic: **from dGPU-only, the iGPU is not on the PCI
bus at all** -- `lspci` shows no Intel display controller -- so nothing can
confirm it works before the reboot that depends on it. Route users through
Dynamic first.

Ordering in `set_mode()` matters and is pinned by a test: structural refusals
("the two variables disagree") come *before* the risk gate, so a genuinely broken
variable pair is never masked by a boot warning.

**dGPU-only mode garbles our own window — `hydroc/desktop.py`,
`webkit_env()`.** WebKitGTK hands frames between its processes as DMA-BUFs, and
that sharing is broken on NVIDIA: the window renders correctly, then minutes
later becomes horizontal streaks of stale video memory with visible vertical
seams, frozen, until it is closed and reopened. In Dynamic mode the Intel iGPU
does this work and it never appears. Selecting **dGPU only** removes the iGPU
from the PCI bus, leaving `renderD128` on `nvidia` as the only render node — so
a setting we ship breaks the app that ships it. The window now sets
`WEBKIT_DISABLE_DMABUF_RENDERER=1` for itself when NVIDIA is the only render
node, and leaves hybrid machines on the fast path. Diagnose it with
`udevadm info --query=property --name=/dev/dri/renderD128 | grep ID_PATH` and
`grep DRIVER /sys/class/drm/renderD128/device/uevent`. Note the shape of the
corruption before blaming the page: streaks with seams are a buffer-sharing
artifact, not anything the UI drew.

**The driver's DMI table is not the whole story.** `install.sh` refuses to run
off a HYDROC-16, deliberately. `compat_probe.py` gathers evidence about a
sibling chassis read-only; a good result justifies adding a board to the
allowlist, never bypassing the guard.

**Kernel updates break the module — mitigated by DKMS.** A stale hand-installed
copy in `/lib/modules/<ver>/updates/` *shadows* DKMS's `updates/dkms/`;
`install.sh` purges those. Symptom is "hwmon is down", not "module rejected".

**Never unload the module without checking there is a file to load back —
`hydroc/kmod.py`.** A rolling-distro kernel upgrade replaces
`/lib/modules/<version>` while the old kernel is still running. Everything keeps
working, because the modules are resident; but there is nothing on disk to load,
and DKMS has built for the kernel you will boot **next**. `modprobe -r` then
succeeds where `modprobe` cannot, leaving no driver and `0x0741` bit 0 clear
(§4.1) until a reboot — irreversible, from a button labelled Repair. This is
*not* the shadowing trap above: there DKMS is the mitigation, here DKMS is
exactly what does not help. `safe_to_reload()` gates both unload sites
(`hydroc/server.py` Repair, `install.sh`), `doctor` reports it as **kernel
module tree**, and the reload Repair is withdrawn while it is true.

Note also that `dkms status` is per-kernel, so during that window it lists the
next kernel and not the running one. Reading that as "not DKMS-managed" and
recommending a rebuild is confident wrong advice (§4.3); `diagnose()` special-
cases it.

**The EC accessor must stay serialised.** `/proc/acpi/call` is one global file.
`EC._lock` handles it; do not remove it. A garbled reply must raise
`ECUnavailable`, never `ValueError`.

**`FAN_MODE_USER` (`0x0751` bit 7) is a one-way door.** Arming it takes the fans
off automatic and they stop, and *clearing the bit does not hand control back* —
only a power cycle does. `fan_write_probe.py` refuses to arm it without
`--i-will-power-cycle`.

**Never read the fan tacho registers** (`0x0464/5`, `0x046C/D`) through `ECRR`.
It correlates with the fans stopping. hwmon reports the same values safely.

**Anything resolved from `$HOME`, `$USER`, `$SUDO_USER` or `$XDG_*` is
launcher-dependent.** `ite8291r3-ctl` lives in a user pipx venv; under `sudo` it
resolves, under systemd it does not. Adding a second way to start a daemon adds
a second environment for every path lookup in it. DESIGN.md §4.4.

**Never ask "can I import X" — ask `hydroc.deps`.** This trap has landed three
times: `ite8291r3-ctl` under `pkexec`, `bleak` under systemd, and `install.sh`
telling a tester to `pip install bleak` without `sudo`, which lands in
`~/.local` where the root sidecar cannot see it. The daemons run as **root under
systemd**, so an import in the calling shell answers a different question.
`hydroc/deps.py` is the only correct answer: it probes in a subprocess that
reproduces the daemon's environment (root, `HOME=/root`, no inherited
`PYTHONPATH`), returns **three** values — ok / missing / *unknown when the
caller is not root* — and owns the install advice so no two surfaces can print
different remedies. `install.sh`, `doctor` and `lppd` all go through it.

    python3 -m hydroc.deps check bleak     # 0 = ok, 1 = missing, 2 = unknown

Adding a dependency means adding a `Dep` there, not an `import` in a check.

**An unprivileged check is UNKNOWN, not FAILED.** The desktop app runs as the
user, the daemon as root. `diagnose()` marks root-requiring checks `needs_root`
and returns them `unknown` when the caller is not root. Reporting them as
failures told a user their keyboard library was missing when it was installed
and working. DESIGN.md §4.3.

**`ite8291r3-ctl` changed its API between 0.3 and 0.4** (`usb_channel` removed,
`get()` re-signatured). `_ite_handle` picks by capability probe. `0x600B` is in
no released version's `PRODUCT_IDS`, so `kbctrl` owns its own list.

**A cached BLE address is not a reachable device.** `bluetoothctl devices` keeps
entries long after a peripheral goes silent. The LPP dock stops advertising once
connected-then-dropped, so `bleak` can never rediscover it — attach via BlueZ's
existing D-Bus object instead.

**The EC lightbar registers are inert** (`0x0748`–`0x074B`). The chin bar is ITE
8233 over hidraw, full stop.

**Renaming a setting key produces permanent phantom drift.** Add renames to
`LEGACY_KEYS`; never alias them in `read_state`.

**Only zero-current battery voltage readings are meaningful.** Under charge,
`voltage_now` reports the charger's applied voltage.

---

## Open questions

**Fan control — answered. A userspace fan curve works.** Registers:

```
0x0751  MANUAL_FAN_CTRL   b2:0 level, b4 TURBO, b5 HIGH, b6 BOOST, b7 USER
0x075B/C  PWM_1/2         0..200 (PWM_MAX), hwmon rescales to 0..255
0x07C5  UNIVERSAL_FAN_CTRL  b7 SPLIT_TABLES  (see below -- the name is right)
0x07C6  AP_OEM_6            b2 ENABLE_UNIVERSAL_FAN_CTRL
0x0F00/10/20  CPU DownT / UpT / Duty   16 points each
0x0F30/40/50  GPU DownT / UpT / Duty
```

Verified 2026-08-30 with `0x0741` bit 0 confirmed set — the earlier null ran with
it clear and was void. `pwm1` moved 76 → 102, which is EC raw 80 = **40%**,
exactly our curve's point 2 (`UpT 50 / DownT 45 / Duty 40`), selected when the CPU
touched 50 °C and **held at 40% as it fell to 48 °C** because `DownT` 45 had not
been crossed. Both the duty and the hysteresis we wrote were honoured.
**`0x07C6` bit 2 is reversible** — unlike `FAN_MODE_USER`.

Three things to know before touching it:

* **Populate the tables BEFORE setting the enable bit.** They ship empty
  (96 bytes of `0x00`) and the bit ships clear. Enabling first hands the fans a
  curve that reads zero at every temperature.
* **Write an aggressive curve, not a quiet one.** If an enable bit ever turns out
  to be one-way, stuck-loud is recoverable and stuck-hot is not.
* **`0x1804`/`0x1809` read `0xFF` through `ECRR`** — unmapped. Upstream's "WMI
  interface only" is confirmed; they are not a fallback anyone is neglecting.

Tools: `fan_table_write_probe.py` (is the region writable — bounded, restores),
`fan_universal_enable_probe.py` (enable, observe, restore, and measure
reversibility), `fan_curve.py --read/--write`, `fan-curve-hydroc16.json` (ours,
not vendor data).

**Performance modes: answered — they are not in the firmware.** The button
raises WMI `0xB0`, `uniwill-laptop` maps it to `KEY_F14`, and nothing else
happens; on Windows the OEM service decides. We listen for the keypress and
apply our own presets. DESIGN.md §3.7.

**LPP dock.** The RX characteristic is a *mixed* channel: ASCII (`sw` → `"MCU
F/W Version: 2.0.0.4"`) interleaved with framed replies (`FE 31 05 02 EF`,
opcode `0x31`, payload `0x05`). Notifications can arrive **fragmented** — any
parser must reassemble on `FE`…`EF`. Control Center has `strPumpStatus` and
`LCPUMP_DUTY`, so state is readable and the pump may take a duty rather than
four modes. `lppd` keeps the last 40 notifications for correlation.

**Low EC RAM (0x00-0xFF) is a fourth address space, and it is now partly
mapped -- `lowec_probe.py`.** Everything else in this project reaches the EC
through `\_SB.INOU.ECRR/ECRW` (MMIO) or `\_SB.AMW0.WMBC` (WMI); both land in
the *extended* space and neither can see below 0xFF. The standard ACPI EC space
lives there, reachable via `ec_sys` at `/sys/kernel/debug/ec/ec0/io`, and
tuxedo-drivers uses it as the mailbox that drives the extended window.

Decoded 2026-09-28 from one dump plus a 140-sample survey across a 1938 -> 1530
mA taper, by matching bytes against sysfs values read at the same moment:

| bytes | contents |
|---|---|
| `0x02-0x03` | design capacity, mAh LE16 (6400) |
| `0x04-0x05` | full-charge capacity, mAh LE16 (5800) |
| `0x34-0x35` | **charge current, mA LE16** |
| `0x36-0x37` | `charge_now`, mAh LE16 |
| `0x38-0x39` | voltage, mV LE16 |
| `0x6A`, `0x6B` | PL1, PL2 watts (mirrors `0x0783`/`0x0784`) |
| `0xA4-0xA5` | a second copy of the current |
| `0xAB`, `0xAC` | capacity percent, duplicated |

**`0x35` is the high byte of the current register, not a disguise mechanism.**
A user reported that holding it with a write loop "freezes current_now at a
suppressed value while charge_now keeps rising", and read that as the machinery
behind the phantom climb. It is simpler than that: writing the high byte of the
current register caps the number handed to the OS, and charging was never
affected. That is a userspace lie, not evidence the EC tells the same one.

**It does give the phantom a signature at the source.** During a real event the
prediction is `0x34-0x35` reading 0x0000 while `0x36-0x37` keeps climbing --
the EC advancing its own charge counter with no current behind it. If
`0x36-0x37` freezes too, the climb is happening further up and the counter is
innocent. Nobody has caught a phantom with this instrumentation yet.

**A single dump cannot tell a decode from a coincidence.** `0xA9` read `0x59`
while capacity was 89%, which looked conclusive. It never moved while capacity
climbed to 91%. The survey exists because of that class of error, and it caught
this one in its first run.

Still unidentified and worth a look if anyone is down there: `0x49` (27-31),
`0x4C` (50-57) and `0x65` (179-191) all move continuously and look like
thermal or fan telemetry; `0xAD` increments about once a second; and
`0xC0-0xD0` mirrors the structure of `0x00-0x10` with different values (4400
in both capacity slots) despite there being only one battery in
`power_supply`.

**Charging modes do nothing observable, and the EC claims they do.** Neither
`Trickle` nor `Long_Life` caps charging over a cycle. Do not present them as
percentage caps.

`0x078E` bit 3 is the vendor's **capability flag** for the charging profiles.
tuxedo-drivers gates `uw_has_charging_profile()` on exactly that read; mainline
defines `CHARGING_PROFILE BIT(3)` and never reads it, which is why we assert
`BATTERY_CHARGE_MODES` from DMI instead. Measured 2026-09-06: `0x078E` = `0xFC`,
so **bit 3 is set** -- the EC advertises support for profiles that do nothing.

That byte is trustworthy, and it was worth checking, because `0xFC` is one bit
away from the `0x0984` failure. Two things clear it: `0x0780`-`0x079F` reads
`0x00` everywhere else (unmapped space reads `0xFF`, so this is a real value in
an otherwise empty window), and `0x0783`/`0x0784` in the same dump held `0x23`
and `0x2D` -- 35 W and 45 W, matching the running PL1/PL2 exactly. It is a
capability flag and not live state: switching Stationary -> High Capacity via
`charge_types` and re-reading left bit 3 set.

**Our write is not the problem.** `uw_set_charging_profile()` reads `0x07A6`,
masks `~(0x03 << 4)`, ORs in `profile << 4`, writes it back. Byte for byte what
`charge_profile_probe.py` and `hydroc` do -- no init step, no enable bit, no WMI
call, nothing to re-apply beyond resume. If the profiles work anywhere, they
work with this write, so "we are driving it wrong" is closed.

**tuxedo-drivers has no numeric charge limit for Uniwill at all.** `0x07B9`
appears nowhere in it; the only `charge_control_end_threshold` in the tree is
Clevo's FlexiCharger, a different platform. On the reference implementation
Uniwill battery care *is* the profiles, which suggests `0x07B9` may be vestigial
across the line rather than only on this SKU.

Their per-board exclusions are `PF5PU1G`, `LAPQC71A`, `LAPQC71B` and `A60 MUV`
-- no Stellaris, and Stellaris is Uniwill (every SKU lands in
`uniwill_keyboard.h`/`uniwill_leds.h`, none in the Clevo files). So Tuxedo ships
these profiles on Stellaris 16 gated on nothing but that bit. Whether they do
anything *there* is unknown to us and is the open question with them.

> **RETRACTED 2026-09-24.** Two independent reports, one of them on a
> **HYDROC-16 G1** -- the same board -- say Stationary *does* work: charging
> slows near 80%, stops entirely around 82-83%, and the reported percentage
> then climbs to 100% at roughly 2% every 5-10 s with `current_now` at **zero**
> the whole way, ending at "Fully charged". The disguise is below the OS, so
> every consumer of `power_supply` telemetry sees a normal full charge.
>
> **Our run could not have seen it.** The first sample of 2026-09-07 reads
> `ac=1, status=Charging, cap=61%, 4998 mA` -- the probe wrote the profile into
> a cycle that was already running. That is exactly the plug-in-latch caveat
> the same run's summary carried and nobody acted on. Our own negative control
> agrees: raising to High Capacity after Stationary settled produced no resume,
> which means that 100% was genuinely full, which is what you get when the
> ceiling never armed.
>
> So the measurements below stand as measurements and are withdrawn as a
> conclusion about the hardware. What they establish is that *an unarmed cycle*
> charges normally -- not that the profiles do nothing.
>
> Reported arming conditions, still confounded: the profile selected **before
> the charger is connected**, and a prior discharge to <5%. One report notes
> the deep discharge was needed; neither isolates it from the plug-in ordering.
>
> **Three runs separate them**, and a discharge to shutdown provides the first
> for free:
>
> | run | deep discharge | profile set before plug-in | isolates |
> |---|---|---|---|
> | A | yes | yes | nothing — both conditions met |
> | B | yes | **no** (plug in first, then select) | the deep discharge alone |
> | C | **no** (stop around 40%) | yes | the ordering alone |
>
> A arming while B and C do not means both are needed. B arming alone means
> the ordering is irrelevant. C arming alone means the deep discharge is
> folklore. Running only A — which is what everyone does, because it is what
> the report describes — can never distinguish them.
>
> **And the reporter is on different hardware.** Their board is an XMG NEO 16 /
> TongFang `X6AR5xxY`. A negative result here does not contradict them.
>
> Method note for anyone repeating this: `charge_now` here moves in exact
> 64000 uAh steps -- exactly 1% of `charge_full` -- so it is derived from
> `capacity`, not an independent coulomb count. An implied-current figure
> computed from it is the faked number restated. `current_now == 0` during a
> rising percentage is the part that cannot be explained away.

**Measured 2026-09-07, on a cycle that could not arm the ceiling:**
`charge_profile_probe.py`, 512 samples over 2 h 11 m. Charge to termination
under Stationary, then raise the profile twice without discharging -- if a
lower profile terminated lower, the pack would sit below the higher profile's
target and the charger would have no choice but to restart.

| profile | settled (31 samples / 300 s at 0 mA) | resumed on raise |
|---|---|---|
| Stationary | 16677000 uV = **4.1692 V/cell** | -- |
| Balanced | 16677000 uV = **4.1692 V/cell** | no |
| High Capacity | 16654000 uV = **4.1635 V/cell** | no |

Stationary and Balanced are identical to the microvolt. The whole spread is
5.7 mV/cell against a measured reproducibility of ~12 mV within a session and
~47 mV across sessions, and High Capacity settled *lower* than Stationary --
the wrong direction for any care mechanism, which is what noise looks like.
Every leg ended `charge_now == charge_full == charge_full_design == 6400000`,
and every settled reading carried `threshold: 80, reached: 0` at a genuinely
terminated pack, reproducing 2026-08-30 independently under all three profiles.
Raw data: `charge-profiles.csv`, `charge-profiles.json`.

`0x07C6` read `0x04` on all 512 samples -- bit 2, the fan-control enable, and
nothing else ever. **ERM never armed** through a full charge and forty minutes
of terminated float, so that lead is closed for the charge phase.
`BATTERY_CHARGE_FULL_OVER_24H` (bit 3) never set either, but that needs a night
plugged in to mean anything: worth one `ec_poke.py read 0x07C6` after one.

**This closes nothing.** The run above measured an unarmed cycle. Four things
remain untested, and the result
above must not be read as more than it is:

- **The floor** -- the recharge threshold. A profile that lets the pack fall to
  80% before topping up is real battery care, and it is invisible to every
  measurement we have taken, because a floor does not matter at the ceiling.
  Invert the trick to test it: discharge to ~85%, plug in under High Capacity,
  then step down to Stationary and watch for charging to *stop*.
- **The discharge cutoff** -- whether a profile reserves capacity at the bottom.
  Motivated by a reported ~30% power-off that nobody actually observed. `last -x`
  shows 44 unclean shutdowns since May against 636 boots, spread over 13 hours
  of the day and tapering 16 (Jun) -> 3 (Aug) -> 2 (Sep), which tracks this
  project stabilising rather than the pack. UPower is set to act at 2%
  (`PercentageAction=2.0`) and no battery-critical action appears anywhere in
  the journal. Discriminator unchanged: cell voltage at cutoff, ~3.6 V/cell =
  real reserve and therefore policy, ~3.0-3.2 = the gauge reads high.
  `battery_watch.py` flushes per sample, so it survives the power-off.
- **A plug-in-latched profile.** If the EC only evaluates the profile when the
  charger is connected, the mid-charge raises prove nothing. Rerun with
  `--order high_capacity,stationary` and unplug/replug after the switch.

`compat_probe.py` should report `0x078E` bit 3 read-only for sibling chassis --
it is a runtime capability check we could use instead of a DMI assertion.

**Superseded 2026-10-03: the charge threshold works below a ~4.175 V/cell
ceiling,** and the descriptor claims `BATTERY_CHARGE_LIMIT` again. At 80 the
voltage ceiling arrives first, which is what the run below measured; at 60 the
threshold stopped the charge at 3.93 V/cell. See DESIGN.md §3.2 and
`CHARGE-CEILING-TRIGGER-CHAIN.md`. The original entry follows.

**The charge threshold is never enforced — answered, and the feature dropped.**
A full cycle logged on 2026-08-30 with `charge_ctrl_watch.py`: with `0x07B9`
holding **80% unchanged**, the pack charged **76% → 100% without pausing**, and
`CHARGE_CTRL_REACHED` never armed at any sample, including at 100%. Not a
clobber (the register never moved), not hysteresis (charging never stopped), not
a lost write (it read back correctly throughout). The EC stores the threshold and
never evaluates it.

`charge_control_end_threshold` existed only because `hydroc16g1_descriptor`
claimed `UNIWILL_FEATURE_BATTERY_CHARGE_LIMIT` — our own DMI assertion carried
over from sibling chassis. Nothing in the EC advertises it, and `0x078E` bit 3 is
`CHARGING_PROFILE`, not a charge-limit capability. The bit is now dropped, as
`LIGHTBAR` already was in the same struct, because that attribute is a standard
interface and GNOME and TLP were reading it too. See DESIGN.md §3.2.

**The 30% shutdown.** Machine powers off at ~30% reported charge at idle.
Discriminator: cell voltage at cutoff (~3.6 V/cell = real reserve; ~3.0–3.2 =
gauge reads high). `battery_watch.py` flushes per sample.

**GPU MUX — answered. One byte, two EFI variables, no ACPI path.**

| Mode | `UniWillVariable[0x62]` | `TpvSetup[0x01]` |
|---|---|---|
| iGPU only | `0x01` | `0x01` |
| dGPU only | `0x02` | `0x02` |
| Dynamic / Hybrid | `0x04` | `0x04` |

Found read-only: capture every EFI variable in each BIOS mode and diff
(`efivar_capture.py`, captures committed). Exactly one byte varies in each
variable across all three modes, and `UniWillVariable`'s trailing `0x55` is
unchanged throughout — **no checksum**. The two mirror each other, so writing one
alone desyncs firmware state.

No `MXDS`/`MXMX`/`GMUX`/`NVOP` in the DSDT and no NVIDIA `_DSM` GUIDs, so there
is no runtime switch and this is not Advanced Optimus. Windows writes the same
variables and reboots — that is what Control Center's `GPUmodeSetWarning` is.
**Any implementation still needs a reboot.**

**Corrected 2026-12-03: that searched only the DSDT.** SSDT13 is NVIDIA's
`NvDDSN20` display-switching table, with `MXDM` (get `DPMF`; set via `SDMF` and
SMI `0xB8`) and `DPMF` in system memory (DSDT region `TPNV`). MechControl-RE uses
it for Advanced Optimus under Windows: in hybrid mode the BIOS leaves `DPMF` at
3, and NVIDIA's driver switches live when it reads 4. **On Linux it changes
nothing yet** — NVIDIA's Linux driver has no dynamic display switching, so the
EFI-variable mode and its reboot remain the way here. The full note is in
DESIGN.md §7.7. Do not call `MXDM`'s set path casually: untested, an SMI, and a
panel changing GPU under a running compositor.

**envycontrol was never the tool** — it configures which GPU the stack renders
on, not hardware routing. Its failure was never evidence about this machine.

**The EC's volatility backstop does not apply here.** A power cycle restores EC
defaults; EFI variables are non-volatile. Only ever write values the firmware
itself produced — all three are recorded above — and never invent a fourth.

Also: in dGPU-only the **Intel GPU leaves the PCI bus entirely**, and the
external outputs are wired to the dGPU so **iGPU-only kills external displays**.

---

## Next

1. **Done — universal fan control works, and it is in the app.** See the fan
   entry above. Curves live in `hydroc/fancurve.py`, one pair per preset, with
   "populate then enable" enforced in code rather than remembered.
2. **Answer the emergency-override question.** With universal control on, the EC
   is running *our* table, and §4.2 established the firmware's own ramp lives on
   the same loop we are overriding. Nobody has tested whether it still saves you
   at Tjmax. That answer decides whether `MIN_DUTY` (currently 25%) can come
   down and the stock silent-below-55 °C band can come back — right now we give
   it up on purpose, and the UI says so.
3. **Charge threshold — works below the voltage ceiling (2026-10-03).** The
   earlier "not enforced" was an artefact of testing only at the default 80.
   Feature bit restored. Open: `CHARGE_CTRL_REACHED` at the stop, the 47-vs-60
   gap, a clean run with 60 set before AC, profile × threshold interaction, and
   `0x07D0` (the lower threshold, never read). See DESIGN.md §3.2.
4. **LPP**: decode the `0x31` reply frame; probe the ASCII console (`?`, `help`)
   carefully — it drives a pump.
5. **GPU mode in the app**, if it is wanted: read the byte for status, write
   both EFI variables to switch, reboot to apply. Only ever write the three
   values the firmware itself produced (DESIGN.md §7.7) — never invent a fourth.
   Note this is the one write in the project with no power-cycle backstop, so it
   deserves to be a deliberate decision rather than something added because it
   became possible. **envycontrol is not an alternative** and integrating it was
   dropped: it changes which GPU the stack renders on, not hardware routing.

6. **Rust port.** `hydrocd` + Tauri v2 reusing `ui/index.html` unchanged. Note
   Tauri on Linux uses webkit2gtk, so it carries the same 130 MB dependency the
   Python desktop app does. `Intent` and `Observed` as distinct types would have
   made several bugs here compile errors.

---

## How to work on this

**Check published sources before probing. This has now paid off four times** —
the chin bar protocol was in tuxedo-drivers `ite_8291_lb.c`, the TDP latch was
in tuxedo-drivers, the LPP protocol was in LibreLPP, and bleak's own source
explained a reconnect failure that three rounds of guessing did not. Sources
worth checking first: `uniwill-laptop/uniwill-acpi.c` (**our own vendored
driver — read the headers**), `tuxedo-drivers`, `qc71_laptop`, OpenRGB, the
DSDT in `kbctrl/dsdt.dsl`, and `hydroc-driver/` for the Windows app's own
config and strings (use `strings -el` — .NET stores UTF-16).

**The reference driver is NOT ahead of the vendored one on battery writes.**
`hydroc-driver/uniwill-acpi.c` routes `0x07B9` through the `SCHG` ACPI method —
but **`SCHG` exists in no DSDT on this machine** (0 hits in both `kbctrl/dsdt.dsl`
and `hydroc-driver/dsdt.dsl`; it lives only in the never-loaded FIXCGLM overlay,
`hydroc-driver/acpi_table_fix.asl` / `Misc/ssdt12.dsl`). The reference driver is
older upstream plus April-session patches calling a method that does not exist in
this firmware. The overlay's *shadow-register map* does not survive testing either:
`0x0497` and `0x04AB` are live-window and unwritable, `0x087F` rejects writes,
and `0x07CD` is the overlay's own readback slot. Its "ECRW is dead" premise is
disproven in both directions (see DESIGN.md §3.2). Also note the April tree names `0x07CC` `CHARGE_PRIO` while
newer upstream calls it `USB_C_POWER_PRIORITY` — that tree's register semantics
are local guesses and at least one is a mis-naming.

**Suspect the instrument before the hardware.** In one session: `0x07A5`
"arbitration" that was EC-busy from our own polling, an "EC override" that was
a write never landing, a fan stall caused by our reads, a "missing library" that
was a permission error, and a "cached address" that was not a reachable device.
Every one looked like a hardware finding. When something surprising happens, the
measurement apparatus is the first suspect, not the last.

**Verify hardware claims empirically, and say what was actually observed.**
"Connect succeeded and a log line printed" is not "the dock responded". The
transport is write-without-response; only a fan you can hear settles it.

**Change one thing at a time.** A fix and a workaround applied together taught
us nothing about which mattered — the `sw`-sent-twice theory is still unproven
because the UI's Apply button changed in the same step.

**Run the tests before and after.** Stdlib `unittest`, no dependencies, no
hardware access:

```bash
python3 -m unittest discover -s tests -t .
```

They pin the things that have already caused real bugs rather than chasing
coverage: the half-scale PL4 quantiser, renamed keys becoming phantom drift, the
LPP pump codes that are deliberately *not* in speed order, presets staying
applicable (an odd PL4 can never be matched after it is applied), and the two
rules that were learned the hard way — an unprivileged dependency check is
UNKNOWN and never FAILED, and a module is never unloaded without a file to load
back.

Every test was verified by mutation: break the behaviour it claims to protect
and it fails. A test that cannot fail is decoration. One trap when doing that
yourself — restoring a source file can leave stale `__pycache__` that shadows it,
so the suite goes on testing the mutated code. Run `python3 -B` and clear
`__pycache__`, or you will debug the harness instead of the code.

**Write the corrections down.** DESIGN.md carries several entries that say "this
was wrong and here is why". They are worth more than the entries that were right
first time.


## `0x07C5` bit 7 (SPLIT_TABLES): what it actually does

Raised because the Windows per-mode dumps read `0x07C5 = 0` in all four
modes while this project sets bit 7, and an unexplained divergence in the fan
path is worth closing. Traced in EC `117.ELUK`.

**The kernel driver is no help.** `uniwill-acpi.c` defines
`SPLIT_TABLES BIT(7)` and never references it again -- zero uses outside the
`#define`. The name is transcribed from Uniwill's header, not derived from
behaviour.

**The firmware settles it.** At `bank3:0x8F58` there is a three-condition
gate, and all three must pass:

```
8F58  MOV DPTR,#0x07C5 / MOVX A / ANL A,#0x80 / JNZ +3 / LJMP 0x9088
8F63  LCALL 0xD00C  -> reads 0x0741 & 0x01   (ENABLE_MANUAL_CTRL)
      JNZ +3 / LJMP 0x9088
8F6B  MOV DPTR,#0x07C6 / MOVX A / ANL A,#0x04 (ENABLE_UNIVERSAL_FAN_CTRL)
      JNZ +3 / LJMP 0x9088
8F76  ... reached only with all three set
```

So bit 7 is not an independent feature flag. It is one of three enables for a
distinct code path, alongside the kernel driver's master switch and the
universal-fan-control enable.

**And the two paths differ in exactly the way the name promises.** The
bit-7-clear path at `0x9088` runs the check once, from `0x0670`, writing one
target at `0x0672`. The bit-7-set path at `0x8F76` runs it twice, mirrored:

| | first fan | second fan |
|---|---|---|
| guard | `0x1804` | `0x1809` |
| input | `0x0461` | `0x0469` |
| target | `0x0672` | `0x0673` |

Identical instruction sequence, different registers. With bit 7 clear the EC
drives one combined result; with it set, the two fans are handled
independently.

### Conclusion: keep it set

Setting bit 7 is correct for what this project does. We write two different
tables -- the CPU and GPU curves genuinely differ, in the vendor's own data as
well as ours -- and independent handling is the only way both are honoured.

That Control Center leaves it clear is interesting rather than alarming: it
populates both tables too, so on Windows the GPU table may simply not be
consumed. Worth knowing if a fan question ever comes up, but it is not a
reason to match.

**Confidence.** The three-condition gate and the mirrored two-fan structure
are read directly from the instruction stream and are solid. That `0x0461`
and `0x0469` are the per-fan inputs is inference from position in the live
`0x04xx` window, not confirmed.


## The participant's method was never actually followed (2026-10-03)

Two arming conditions were reported from the outset: the profile selected
before the charger is connected, and **a prior discharge below 5%**. The
second was never tested. Not once, in a month.

The lowest charge in any log before tonight:

```
ceiling-test.csv       2026-09-28   35%
phantom-check.csv      2026-09-28   40%
battery-v.csv          2026-08-18   56%
charge-profiles.csv    2026-09-10   61%
wmi-ceiling.csv        2026-09-28   65%
chargectrl.csv         2026-08-23   87%
---------------------------------------
discharge-newpack.csv  2026-10-03    2%   <- first time below 5%
```

Thirty-three points short of the stated condition, across thirteen logs and
five weeks. Every "the threshold does nothing" result was produced without
meeting the precondition the only outside report said was required.

### What tonight settles, and what it does not

**Ruled out:** the profile/threshold must be set before the charger is
connected. Tonight's threshold was changed with the charge already running
and the EC acted on it within one sample.

**Still confounded:** tonight was the first discharge below 5% *and* the
first threshold set below the voltage ceiling. Both firsts, one session.
Either could be what made the behaviour visible, and this run cannot
separate them.

### The test that separates them

Run C from the matrix above, now with a specific target:

1. Discharge to about **40%** — below the threshold, well above 5%.
2. Set the threshold to **60**.
3. Charge, and integrate.

**Caps near a reported 47% again** → the deep discharge is irrelevant; what
mattered all along was setting the threshold below the voltage ceiling, and
the reported arming condition is folklore.

**Runs past, to the ceiling** → the deep discharge armed something, the
participant was right, and their XMG report describes this hardware after
all.
