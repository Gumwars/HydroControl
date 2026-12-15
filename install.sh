#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# HydroControl installer — Eluktronics HYDROC-16 G1 only.
#
# Installs: the patched uniwill-laptop kernel module, boot-time module loading,
# and the systemd units that re-apply EC settings after every power cycle.
#
#   ./install.sh            full install, and every update after it
#   ./install.sh --check    verify prerequisites, change nothing
#   ./install.sh --module   rebuild + reinstall the kernel module only
#                           (with DKMS this is rarely needed — it rebuilds itself)
#
# Root never runs this checkout. A full install copies it to $APP, owned by
# root and writable by nobody else, and points every unit and the launcher
# there: whatever can write to a checkout in your home could otherwise change
# what root runs at the next restart. Re-run it after every `git pull` -- that
# one command is the update.
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# Must match hydroc.deploy.INSTALL_ROOT (a test holds them together).
APP=/opt/hydrocontrol
KERNEL="$(uname -r)"
MODE="${1:-full}"

c_ok()   { printf '  \033[32m✓\033[0m %s\n' "$1"; }
c_bad()  { printf '  \033[31m✗\033[0m %s\n' "$1"; }
c_warn() { printf '  \033[33m!\033[0m %s\n' "$1"; }
step()   { printf '\n\033[1m%s\033[0m\n' "$1"; }
die()    { printf '\n\033[31mAborted:\033[0m %s\n' "$1" >&2; exit 1; }

# ── 1. Right machine? ────────────────────────────────────────────────────────
# EC register layouts differ between chassis. Writing HYDROC-16 addresses on a
# different board could set anything at all, so this is a hard stop.
step "Checking hardware"
VENDOR="$(cat /sys/class/dmi/id/sys_vendor 2>/dev/null || echo unknown)"
# Not board_name alone. Prema Mod rewrites it, and a BIOS flash clears the DMI
# strings until they are stamped back -- the vendor package ships AMIDEWIN
# tools for exactly that. Any of the three identifiers will do; the vendor
# check is what keeps this off another chassis.
BOARD="unknown"
for f in board_name product_name product_sku; do
  V="$(cat "/sys/class/dmi/id/$f" 2>/dev/null || true)"
  [[ "$BOARD" == unknown && -n "$V" ]] && BOARD="$V"
  if [[ "$V" == HYDROC-16* ]]; then BOARD="$V"; MATCHED=1; break; fi
done
if [[ "$VENDOR" == "ELUKTRONICS" && -n "${MATCHED:-}" ]]; then
  c_ok "$VENDOR / $BOARD"
elif [[ "${HYDROC_ASSUME_SUPPORTED:-}" == "1" ]]; then
  # Same escape hatch as the daemon, and just as loud. For blank DMI after a
  # firmware flash -- not for another chassis.
  c_warn "$VENDOR / $BOARD — NOT identified as a HYDROC-16; proceeding on
       HYDROC_ASSUME_SUPPORTED=1. If this is not a HYDROC-16, stop now: its EC
       register map is specific to this chassis."
else
  c_bad "$VENDOR / $BOARD"
  die "HydroControl is only validated on the Eluktronics HYDROC-16 G1.
       Its EC register map is specific to this chassis — running it elsewhere
       could write unknown values to your embedded controller. Not proceeding.
       If you have just flashed firmware, the DMI strings may need re-stamping
       with the vendor's DMI tool first."
fi

# ── 2. Prerequisites ─────────────────────────────────────────────────────────
step "Checking prerequisites"
MISSING=()
[[ -d "/lib/modules/$KERNEL/build" ]] && c_ok "kernel headers for $KERNEL" \
  || { c_bad "kernel headers for $KERNEL"; MISSING+=("linux-headers (matching your kernel)"); }
command -v gcc >/dev/null && c_ok "gcc" || { c_bad "gcc"; MISSING+=("base-devel"); }
command -v make >/dev/null && c_ok "make" || { c_bad "make"; MISSING+=("base-devel"); }
python3 -c 'import sys; sys.exit(0 if sys.version_info>=(3,10) else 1)' 2>/dev/null \
  && c_ok "python $(python3 -V 2>&1 | awk '{print $2}')" \
  || { c_bad "python >= 3.10"; MISSING+=("python"); }

if modinfo acpi_call >/dev/null 2>&1; then c_ok "acpi_call module available"
else c_bad "acpi_call not installed"; MISSING+=("acpi_call-dkms (AUR)"); fi

# Every dependency question goes through hydroc.deps, which probes in a
# subprocess reproducing the daemon's environment (root, HOME=/root, no
# PYTHONPATH). Asking it here rather than importing in this shell is what stops
# the installer drifting away from what the daemon can actually load -- the
# trap in DESIGN.md 4.4, which reached a tester through this file.
# Returns 0 present, 1 missing, 2 unknown (we are not root, so we cannot know).
dep_detail=""
dep_rc=0
dep_check() {
  if dep_detail="$(PYTHONPATH="$DIR" python3 -m hydroc.deps check "$1" 2>&1)"; then
    dep_rc=0
  else
    dep_rc=$?
  fi
}

# Global, not per-user: the daemon runs as root and imports only from
# root-owned paths, so a copy in someone's home is deliberately not used.
dep_check ite8291r3-ctl
case $dep_rc in
  0) c_ok "ite8291r3-ctl (keyboard RGB) $dep_detail" ;;
  2) c_warn "ite8291r3-ctl (keyboard RGB) -- not checked; re-run with sudo" ;;
  *) c_bad "ite8291r3-ctl not found (keyboard RGB will be unavailable)"
     MISSING+=("ite8291r3-ctl  --  sudo pipx install --global ite8291r3-ctl") ;;
esac

if ! command -v pipx >/dev/null; then
  c_warn "pipx not installed -- needed to install ite8291r3-ctl"
fi

# bleak drives the LPP cooling dock. Optional on purpose: most owners do not
# have a dock, and it should not block an install for a machine that will
# never use one. The sidecar simply will not start without it.
dep_check bleak
case $dep_rc in
  0) c_ok "bleak (LPP cooling dock) $dep_detail"; HAVE_BLEAK=1 ;;
  2) c_warn "bleak (LPP cooling dock) -- not checked; re-run with sudo"
     HAVE_BLEAK=0 ;;
  *) c_warn "bleak not importable by root -- LPP cooling dock control unavailable"
     while IFS= read -r _l; do c_warn "  $_l"; done <<< "$dep_detail"
     c_warn "  Then re-run this installer -- hydroc-lpp.service is skipped below."
     HAVE_BLEAK=0 ;;
esac

if ((${#MISSING[@]})); then
  printf '\nInstall these first:\n'
  printf '  %s\n' "${MISSING[@]}"
  printf '\n  paru -S acpi_call-dkms base-devel python pipx linux-cachyos-headers\n'
  printf '  sudo pipx install --global ite8291r3-ctl\n'
  die "missing prerequisites"
fi

if [[ "$MODE" == "--check" ]]; then
  step "Check only — nothing changed."
  exit 0
fi

[[ $EUID -eq 0 ]] || die "run with sudo (it installs a kernel module and systemd units)"

# ── 2b. Deploy the root-owned copy ───────────────────────────────────────────
# Everything below this runs from $APP, not from here. --module leaves it
# alone: it is also what Repair runs, from $APP itself, to rebuild the driver.
if [[ "$MODE" != "--module" ]]; then
  if [[ "$(realpath "$DIR")" == "$(realpath -m "$APP")" ]]; then
    step "Running from the deployed copy in $APP"
    c_warn "nothing to copy; to update, run the installer from your checkout"
  else
    step "Deploying to $APP"
    # Tracked files only, root-owned, no symlinks -- see hydroc/deploy.py.
    if ! deploy_out="$(PYTHONPATH="$DIR" python3 -m hydroc.deploy "$DIR" "$APP" 2>&1)"; then
      printf '%s\n' "$deploy_out" | tail -15
      die "could not deploy to $APP -- output above"
    fi
    while IFS= read -r _l; do
      [[ "$_l" == skipped* ]] && c_warn "$_l" || c_ok "$_l"
    done <<< "$deploy_out"
  fi
  DIR="$APP"
fi

# ── 3. Kernel module ─────────────────────────────────────────────────────────
# From here on $DIR is $APP on a full install, and the checkout only for
# --module.
# DKMS is strongly preferred: without it the module must be rebuilt by hand
# after every kernel update, and the failure is silent — it presents as
# "hwmon is down", not "your module was rejected on vermagic".
DKMS_NAME="uniwill-laptop"
# One source of truth: dkms.conf. Two copies of the version drift.
DKMS_VER="$(sed -n 's/^PACKAGE_VERSION="\(.*\)"$/\1/p' "$DIR/uniwill-laptop/dkms.conf" 2>/dev/null || true)"
[[ -n "$DKMS_VER" ]] || die "no PACKAGE_VERSION in uniwill-laptop/dkms.conf"
# Arch's pacman DKMS hook recovers name and version from /usr/src/<name>-<version>
# by splitting at the LAST hyphen. "1.0-hydroc16" made it register a second
# module, "uniwill-laptop-1.0" version "hydroc16", on the next kernel upgrade --
# which doctor's `dkms status -m uniwill-laptop` then could not see.
[[ "$DKMS_VER" != *-* ]] || die "dkms.conf PACKAGE_VERSION '$DKMS_VER' contains a hyphen;
       the pacman DKMS hook would misread the module name. Use dots."
DKMS_SRC="/usr/src/${DKMS_NAME}-${DKMS_VER}"

purge_manual_installs() {
  # Manually-installed copies live in updates/ and shadow DKMS's updates/dkms/.
  # A stale one from an older kernel is what makes modprobe fail on vermagic
  # instead of falling through to a working module.
  local found=0
  for old in /lib/modules/*/updates/uniwill-laptop.ko*; do
    [[ -e "$old" ]] || continue
    rm -f "$old"; c_warn "removed hand-installed module: $old"; found=1
  done
  (( found )) && depmod -a || true
}

if command -v dkms >/dev/null; then
  step "Installing kernel module via DKMS"

  # Drop every previous registration, this version included (reinstalls), and
  # the misnamed "uniwill-laptop-1.0/hydroc16" the pacman hook made out of the
  # old hyphenated version. Matching on the name prefix of a full `dkms status`
  # is what catches that one: `dkms status -m uniwill-laptop` does not list it.
  while read -r nv; do
    [[ -z "$nv" ]] && continue
    name="${nv%%/*}"; ver="${nv#*/}"
    dkms remove -m "$name" -v "$ver" --all >/dev/null 2>&1 \
      && c_warn "removed previous DKMS registration $name/$ver"
  done < <(dkms status 2>/dev/null | cut -d, -f1 | grep -E "^${DKMS_NAME}[^/]*/" | sort -u)

  # Their sources too. Left in /usr/src, the hook re-registers them on the next
  # kernel upgrade -- that is how the misnamed module came back.
  for old in /usr/src/"${DKMS_NAME}"-*; do
    [[ -d "$old" ]] || continue
    rm -rf "$old"; c_warn "removed old DKMS source $old"
  done

  purge_manual_installs

  mkdir -p "$DKMS_SRC"
  cp "$DIR/uniwill-laptop/"{uniwill-acpi.c,uniwill-wmi.c,uniwill-wmi.h,Makefile,dkms.conf} "$DKMS_SRC/"
  c_ok "sources staged in $DKMS_SRC"

  if ! out="$(dkms add -m "$DKMS_NAME" -v "$DKMS_VER" 2>&1)"; then
    printf '%s\n' "$out" | tail -15
    die "DKMS add failed — output above"
  fi

  # Every installed kernel with headers, not only the running one: otherwise the
  # LTS and alternate-scheduler kernels have no module until the pacman hook
  # next happens to run for them.
  for kbuild in /lib/modules/*/build; do
    [[ -d "$kbuild" ]] || continue
    kver="${kbuild#/lib/modules/}"; kver="${kver%/build}"
    if out="$(dkms build -m "$DKMS_NAME" -v "$DKMS_VER" -k "$kver" 2>&1)" \
       && dkms install -m "$DKMS_NAME" -v "$DKMS_VER" -k "$kver" --force >/dev/null 2>&1; then
      c_ok "built and installed for $kver"
    elif [[ "$kver" == "$KERNEL" ]]; then
      printf '%s\n' "$out" | tail -15
      die "DKMS build for the running kernel failed — output above"
    else
      c_warn "DKMS build for $kver failed (not the running kernel; continuing)"
    fi
  done
  c_ok "will rebuild automatically on every kernel update"

else
  c_warn "dkms not found — falling back to a manual build"
  c_warn "the module will need rebuilding after each kernel update:"
  c_warn "  sudo ./install.sh --module"
  step "Building uniwill-laptop for $KERNEL"
  cd "$DIR/uniwill-laptop"
  make clean >/dev/null 2>&1 || true
  make >/dev/null || die "module build failed — run 'make' in uniwill-laptop/ to see why"
  BUILT="$(modinfo ./uniwill-laptop.ko | awk '/^vermagic/{print $2}')"
  [[ "$BUILT" == "$KERNEL" ]] || die "built for $BUILT but running $KERNEL"
  c_ok "built, vermagic $BUILT"
  purge_manual_installs
  make -C "/lib/modules/$KERNEL/build" M="$PWD" modules_install >/dev/null
  depmod -a
  c_ok "installed to /lib/modules/$KERNEL/updates/"
  cd "$DIR"
fi

# Never unload without a file to load back -- see hydroc/kmod.py. A kernel
# upgrade since boot removes the running kernel's module tree, and the unload
# would succeed where the reload could not.
if ! KMOD_WHY="$(PYTHONPATH="$DIR" python3 -m hydroc.kmod check uniwill-laptop 2>&1)"; then
  die "$KMOD_WHY
       Reboot onto the current kernel, then re-run this installer."
fi
modprobe -r uniwill-laptop 2>/dev/null || true
modprobe uniwill-laptop || die "module installed but would not load — see: dmesg | tail"
LOADED_FROM="$(modinfo -n uniwill-laptop 2>/dev/null || echo '?')"
c_ok "loaded from $LOADED_FROM"

echo uniwill-laptop > /etc/modules-load.d/uniwill.conf
echo acpi_call     > /etc/modules-load.d/acpi_call.conf
c_ok "will load at boot"

[[ "$MODE" == "--module" ]] && { step "Module only — done."; exit 0; }

# ── 4. systemd units ─────────────────────────────────────────────────────────
step "Installing systemd units"
UNITS=(hydroc-apply hydroc-resume hydroc-server)
(( HAVE_BLEAK )) && UNITS+=(hydroc-lpp)
(( HAVE_BLEAK )) || c_warn "hydroc-lpp.service skipped -- bleak not importable by root"
for u in "${UNITS[@]}"; do
  sed "s|@INSTALL_DIR@|$APP|g" "$APP/hydroc/systemd/$u.service" > "/etc/systemd/system/$u.service"
  c_ok "$u.service"
done
systemctl daemon-reload
systemctl enable hydroc-apply.service  >/dev/null 2>&1 || true
systemctl enable hydroc-resume.service >/dev/null 2>&1 || true
c_ok "enabled — EC settings will be re-applied at boot and after resume"
# A running daemon still has the previous copy's modules loaded. Restart what
# is running so the update takes effect; start nothing that was stopped.
systemctl try-restart hydroc-server.service hydroc-lpp.service >/dev/null 2>&1 || true

# hydroc-server is installed but NOT enabled: the daemon has no job when nobody
# is looking at the UI. The unit exists so the desktop app can start it through
# pkexec with journal logging and a clean shutdown.
c_warn "hydroc-server installed but NOT enabled (the desktop app starts it on demand)"

# Before the installer did this itself, the way to get the same result was a
# drop-in per unit repointing it at $APP. Those agree with the units above and
# are kept; one that points anywhere else would override them, so say so.
for f in /etc/systemd/system/hydroc-*.service.d/*.conf; do
  [[ -e "$f" ]] || continue
  if grep -E '^(WorkingDirectory=|Environment=.*PYTHONPATH=)' "$f" | grep -qv "$APP"; then
    c_warn "$f points its unit away from $APP -- remove it or fix it"
  else
    c_ok "drop-in $f kept (consistent with $APP)"
  fi
done

# ── 4b. desktop application ──────────────────────────────────────────────────
step "Installing the desktop application"
if python3 -c 'import gi; gi.require_version("Gtk","4.0"); gi.require_version("WebKit","6.0")' 2>/dev/null; then
  cat > /usr/local/bin/hydrocontrol <<LAUNCHER
#!/bin/sh
# HydroControl desktop app. The UI is served by the daemon; this is the window.
# It runs as you, from the deployed copy, so the window and the daemon it
# starts are the same build.
export PYTHONPATH="$APP\${PYTHONPATH:+:\$PYTHONPATH}"
exec python3 -m hydroc.desktop "\$@"
LAUNCHER
  chmod 0755 /usr/local/bin/hydrocontrol
  install -Dm0644 "$APP/hydroc/desktop_files/hydrocontrol.desktop" \
    /usr/share/applications/hydrocontrol.desktop
  command -v update-desktop-database >/dev/null && \
    update-desktop-database /usr/share/applications 2>/dev/null || true
  c_ok "hydrocontrol launcher + application menu entry"
else
  c_warn "GTK4 / WebKitGTK 6.0 not available -- desktop app not installed"
  c_warn "  install them with:  paru -S gtk4 webkitgtk-6.0 python-gobject"
fi

if (( HAVE_BLEAK )); then
  # Not enabled automatically: it holds a BLE connection, and on a machine
  # with no dock that is a scan loop nobody asked for. Owners opt in.
  c_warn "hydroc-lpp installed but NOT enabled. If you have the LPP dock:"
  c_warn "  sudo systemctl enable --now hydroc-lpp"
  c_warn "  (stop LibreLPP first if you use it: systemctl --user disable --now lpp-daemon)"
fi

# Display colour modes: a USER unit, because it is a Wayland client in the
# session. Installed for every user; nothing starts it until the compositor's
# autostart does.
mkdir -p /etc/systemd/user
sed "s|@INSTALL_DIR@|$APP|g" "$APP/hydroc/systemd/hydroc-display.service" \
  > /etc/systemd/user/hydroc-display.service
c_ok "hydroc-display user unit installed (display colour modes, Hyprland)"
c_warn "  start it from your Hyprland autostart:  systemctl --user start hydroc-display"

# ── 5. Done ──────────────────────────────────────────────────────────────────
# doctor is the real verdict: it checks the things this script cannot, like
# whether the module actually bound and whether both RGB devices answer.
step "Verifying"
cd "$APP"
DOCTOR_OK=0
python3 -m hydroc.cli doctor || DOCTOR_OK=1

cat <<EOF

$(printf '\033[1mNext:\033[0m')

  hydrocontrol                        # the desktop app, or:
  sudo systemctl start hydroc-server  # and open  http://127.0.0.1:8781

To update later:  git pull && sudo ./install.sh  (from your checkout)

EOF

if (( DOCTOR_OK )); then
  c_warn "install finished, but doctor reported failures -- see above."
  c_warn "the app will start; the features behind those checks will not work."
  exit 1
fi
c_ok "all checks passed"
