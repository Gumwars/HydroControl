# SPDX-License-Identifier: MIT
"""Deploy a root-owned copy of HydroControl for root to run.

Root's services used to run straight from the checkout, through
WorkingDirectory and PYTHONPATH. A checkout in someone's home is theirs to
change, so whatever could write to it chose what root ran at the next
restart (see hydroc/trust.py). install.sh now copies the tree to
INSTALL_ROOT, owned by root and writable by nobody else, and points every
unit and the launcher there.

What is copied: the files git tracks, when the source is a git checkout, so
untracked data -- probe dumps, vendor firmware, a symlink into someone's
home -- never lands in a root-owned tree. An unpacked bundle has no git; it
is already only what make-bundle.sh chose, so every regular file in it is
copied. Symlinks are never copied: one in the deployed tree is a path root
would follow to wherever the link's owner pointed it.

Reading is done as carefully as writing. This runs as root over a tree its
owner can change while it runs, so every path is opened one component at a
time with O_NOFOLLOW: a file swapped for a symlink to /etc/shadow between
listing and reading is refused, not copied world-readable into /opt. git
runs as the checkout's owner, not as root, because a repository's own config
can name commands for git to run.

The new copy is built beside the old one and swapped in by rename, so a
daemon starting mid-update finds either the old tree or the new one, never
half of each.
"""

from __future__ import annotations

import argparse
import errno
import glob
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field

from hydroc import trust

INSTALL_ROOT = "/opt/hydrocontrol"

# Never part of a deployment, whatever the source.
_SKIP_DIRS = {".git", "__pycache__"}
_SKIP_SUFFIXES = (".pyc",)


class DeployError(Exception):
    """The deployment was refused or failed; nothing at the destination
    changed."""


@dataclass
class Report:
    dest: str
    copied: int = 0
    skipped: list[tuple[str, str]] = field(default_factory=list)
    stamp: dict | None = None


# ── listing ─────────────────────────────────────────────────────────────────

def _as_owner(path: str) -> dict:
    """subprocess arguments that run a command as `path`'s owner.

    Only when we are root and the owner is not: git in a user's repository
    reads that user's .git/config, which can name programs to run (an
    fsmonitor, a pager). Run as the user, that is the user running their
    own code.
    """
    env = {"PATH": "/usr/bin:/bin", "LC_ALL": "C",
           "GIT_TERMINAL_PROMPT": "0"}
    uid = os.stat(path).st_uid
    if os.geteuid() != 0 or uid == 0:
        env["HOME"] = os.environ.get("HOME", "/")
        return {"env": env}
    import pwd
    try:
        pw = pwd.getpwuid(uid)
        home, gid = pw.pw_dir, pw.pw_gid
    except KeyError:
        home, gid = "/", uid
    env["HOME"] = home
    return {"env": env, "user": uid, "group": gid, "extra_groups": []}


def _git(src: str, *args: str) -> str:
    try:
        r = subprocess.run(("git", "-C", src, *args), capture_output=True,
                           text=True, timeout=60, **_as_owner(src))
    except (OSError, subprocess.SubprocessError) as e:
        raise DeployError(f"git {args[0]} failed in {src}: {e}") from None
    if r.returncode != 0:
        raise DeployError(f"git {args[0]} failed in {src}: "
                          f"{(r.stderr or r.stdout).strip()}")
    return r.stdout


def is_git_checkout(src: str) -> bool:
    # A worktree's .git is a file, a clone's a directory.
    return os.path.lexists(os.path.join(src, ".git"))


def manifest(src: str) -> list[str]:
    """Relative paths to deploy from `src`, sorted.

    A git checkout gives its tracked files. A checkout whose git cannot be
    asked is an error, not a reason to fall back to copying everything:
    everything is exactly what this is meant not to copy.
    """
    if is_git_checkout(src):
        names = _git(src, "ls-files", "-z", "--cached").split("\0")
    else:
        names = []
        for d, dirs, files in os.walk(src):
            dirs[:] = sorted(x for x in dirs if x not in _SKIP_DIRS)
            rel = os.path.relpath(d, src)
            for f in files:
                names.append(f if rel == "." else os.path.join(rel, f))
    return sorted(n for n in names
                  if n and not n.endswith(_SKIP_SUFFIXES)
                  and not _SKIP_DIRS.intersection(n.split("/")[:-1]))


def stamp_from_git(src: str) -> dict:
    """What version.py reports, written down: /opt has no git to ask."""
    def one(*args: str) -> str:
        try:
            return _git(src, *args).strip()
        except DeployError:
            return ""
    return {"commit": one("rev-parse", "--short=12", "HEAD") or "unknown",
            "dirty": bool(one("status", "--porcelain", "--untracked-files=no")),
            "date": one("log", "-1", "--format=%cs"),
            "branch": one("rev-parse", "--abbrev-ref", "HEAD"),
            "built": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "source": "deployed"}


# ── reading safely ──────────────────────────────────────────────────────────

class _Skip(Exception):
    pass


def open_beneath(root_fd: int, rel: str) -> int:
    """Open `rel` under the directory `root_fd` without following a symlink.

    Raises _Skip for a path that is absent or is itself a symlink -- git
    tracks symlinks, and those are left out. Raises DeployError when a
    directory on the way is a symlink: git never lists a path through one,
    so that is the tree changing under us.
    """
    parts = rel.split("/")
    if any(p in ("", ".", "..") for p in parts):
        raise DeployError(f"refusing path {rel!r}")
    fd = os.dup(root_fd)
    try:
        for i, p in enumerate(parts[:-1]):
            try:
                nfd = os.open(p, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
                              | os.O_CLOEXEC, dir_fd=fd)
            except FileNotFoundError:
                raise _Skip("missing") from None
            except OSError as e:
                if e.errno in (errno.ELOOP, errno.ENOTDIR):
                    raise DeployError(
                        f"{'/'.join(parts[:i + 1])} is not a directory "
                        f"(a symlink?) -- refusing to read through it") from None
                raise
            os.close(fd)
            fd = nfd
        try:
            return os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW
                           | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=fd)
        except FileNotFoundError:
            raise _Skip("missing") from None
        except OSError as e:
            if e.errno == errno.ELOOP:
                raise _Skip("symlink") from None
            raise
    finally:
        os.close(fd)


# ── writing ─────────────────────────────────────────────────────────────────

def _own(path_or_fd, root: bool) -> None:
    if not root:
        return
    if isinstance(path_or_fd, int):
        os.fchown(path_or_fd, 0, 0)
    else:
        os.chown(path_or_fd, 0, 0, follow_symlinks=False)


def _mkdirs(top: str, rel: str, root: bool, made: set[str]) -> None:
    path = top
    for p in rel.split("/") if rel else []:
        path = os.path.join(path, p)
        if path in made:
            continue
        os.mkdir(path, 0o700)
        os.chmod(path, 0o755)
        _own(path, root)
        made.add(path)


def _copy_one(src_fd: int, rel: str, stage: str, src_owner: int, root: bool,
              made: set[str]) -> None:
    fd = open_beneath(src_fd, rel)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise _Skip("not a regular file")
        # A hard link to a file someone else owns -- root's included -- is a
        # way to have root read it. A checkout's own files are its owner's.
        if st.st_nlink > 1 and st.st_uid != src_owner:
            raise DeployError(f"{rel} is a hard link to a file owned by uid "
                              f"{st.st_uid} -- refusing to copy it")
        _mkdirs(stage, os.path.dirname(rel), root, made)
        mode = 0o755 if st.st_mode & stat.S_IXUSR else 0o644
        out = os.open(os.path.join(stage, rel),
                      os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
                      | os.O_CLOEXEC, 0o600)
        try:
            with os.fdopen(os.dup(fd), "rb") as r, \
                    os.fdopen(os.dup(out), "wb") as w:
                shutil.copyfileobj(r, w)
            os.fchmod(out, mode)
            _own(out, root)
        finally:
            os.close(out)
    finally:
        os.close(fd)


def _clear_leftovers(parent: str, name: str) -> None:
    """Stage and backup trees from an install that died half way."""
    for old in glob.glob(os.path.join(parent, f".{name}.new-*")) + \
            glob.glob(os.path.join(parent, f".{name}.old-*")):
        if os.path.isdir(old) and not os.path.islink(old):
            shutil.rmtree(old, ignore_errors=True)


def deploy(src: str, dest: str = INSTALL_ROOT, *,
           root: bool | None = None) -> Report:
    """Copy `src` to `dest` as described in the module docstring.

    `root` (default: whether we are root) makes the copy root's and insists
    that `dest`'s parent is root's alone; without it the copy belongs to
    whoever runs this, which is what the tests use.
    """
    if root is None:
        root = os.geteuid() == 0
    src = os.path.realpath(src)
    dest = os.path.abspath(dest)
    parent, name = os.path.split(dest)
    if os.path.realpath(dest) == src:
        raise DeployError(f"{src} is already the deployed copy")
    if not os.path.isdir(src):
        raise DeployError(f"{src} is not a directory")
    if not os.path.isfile(os.path.join(src, "install.sh")):
        raise DeployError(f"{src} does not look like HydroControl")
    if os.path.lexists(dest) and (os.path.islink(dest)
                                  or not os.path.isdir(dest)):
        raise DeployError(f"{dest} exists and is not a directory -- "
                          f"refusing to replace it")
    if root:
        os.makedirs(parent, 0o755, exist_ok=True)
        if not trust.root_only(parent):
            raise DeployError(f"{parent} can be changed by someone other than "
                              f"root, so a copy there would not be root's alone")

    names = manifest(src)
    if not names:
        raise DeployError(f"nothing to deploy from {src}")
    report = Report(dest=dest)
    src_owner = os.stat(src).st_uid

    _clear_leftovers(parent, name)
    stage = tempfile.mkdtemp(prefix=f".{name}.new-", dir=parent)
    try:
        _own(stage, root)
        made: set[str] = set()
        src_fd = os.open(src, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        try:
            for rel in names:
                try:
                    _copy_one(src_fd, rel, stage, src_owner, root, made)
                    report.copied += 1
                except _Skip as why:
                    report.skipped.append((rel, str(why)))
        finally:
            os.close(src_fd)

        if is_git_checkout(src):
            report.stamp = stamp_from_git(src)
            path = os.path.join(stage, "build.json")
            with open(path, "x", encoding="utf-8") as fh:
                json.dump(report.stamp, fh, indent=2)
                fh.write("\n")
            os.chmod(path, 0o644)
            _own(path, root)
        os.chmod(stage, 0o755)

        old = None
        if os.path.lexists(dest):
            old = f"{parent}/.{name}.old-{os.getpid()}-{time.monotonic_ns()}"
            os.rename(dest, old)
        try:
            os.rename(stage, dest)
        except OSError:
            if old:
                os.rename(old, dest)
            raise
        if old:
            shutil.rmtree(old, ignore_errors=True)
    except BaseException:
        if os.path.isdir(stage):
            shutil.rmtree(stage, ignore_errors=True)
        raise

    if root and not (trust.root_only(dest) and trust.tree_root_only(dest)):
        raise DeployError(f"{dest} was deployed but is not root's alone -- "
                          f"check its ownership and modes")
    return report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python3 -m hydroc.deploy",
                                 description=__doc__.splitlines()[0])
    ap.add_argument("src", help="the checkout or unpacked bundle")
    ap.add_argument("dest", nargs="?", default=INSTALL_ROOT)
    a = ap.parse_args(argv)
    try:
        r = deploy(a.src, a.dest)
    except (DeployError, OSError) as e:
        print(f"deploy failed: {e}", file=sys.stderr)
        return 1
    build = ""
    if r.stamp:
        build = f", build {r.stamp['commit']}" + \
            (" (dirty)" if r.stamp["dirty"] else "")
    print(f"deployed {r.copied} files to {r.dest}{build}")
    for rel, why in r.skipped:
        print(f"skipped {rel} ({why})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
