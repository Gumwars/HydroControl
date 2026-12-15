# HydroControl persistence units

The EC forgets the charging profile, the custom-profile latch and the CPU power
limits on every power cycle. These units re-apply them.

## Install

`sudo ./install.sh` from the top of the checkout. These files are templates:
the installer copies the tree to `/opt/hydrocontrol`, root-owned, and writes
the units with `@INSTALL_DIR@` replaced by that path. Copying them by hand
leaves the placeholder in, and pointing them at a checkout in your home lets
anything that can write there change what root runs.

## Profile

Settings live in `/etc/hydroc/profile.json`. Create it from the defaults:

    sudo python3 -m hydroc.cli write-default-profile

Then edit. `apply` only writes settings that differ from actual hardware state,
and verifies every EC write by reading it back.

## Check

    python3 -m hydroc.cli drift      # exit 1 if hardware disagrees with profile
    systemctl status hydroc-apply

## Notes

- `WorkingDirectory` and `PYTHONPATH` point at `/opt/hydrocontrol`, never at
  the checkout. Re-run `sudo ./install.sh` after pulling to update that copy.
- `apply` is idempotent; running it repeatedly is safe.
- The resume unit is insurance. Suspend usually keeps the EC powered, but the
  uniwill driver restores several registers on resume, which suggests some
  state is lost.
