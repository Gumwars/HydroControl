# SPDX-License-Identifier: MIT
"""install.sh deploys a root-owned copy, and root runs only that.

Finding #4 of the 2026-11-18 review: the installer wrote units whose
WorkingDirectory and PYTHONPATH were the checkout, so anything that could
write to the checkout chose what root ran at the next restart. hydroc.deploy
now copies the tree to /opt/hydrocontrol and install.sh points every root
service there.

Everything here runs as the ordinary user with root=False: ownership is the
one thing that needs root, and trust.py's tests cover how it is judged. What
is checked is what gets copied, what never does, the modes, and that the
installer and the window agree on where the copy lives.
"""

import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
import unittest
from unittest import mock

from hydroc import deploy

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HAVE_GIT = shutil.which("git") is not None


def _read(name):
    with open(os.path.join(_ROOT, name), encoding="utf-8") as fh:
        return fh.read()


def _write(path, text="x", mode=0o644):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.chmod(path, mode)


def _git(cwd, *args):
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": cwd,
           "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid",
           "GIT_CONFIG_NOSYSTEM": "1"}
    subprocess.run(("git", *args), cwd=cwd, env=env, check=True,
                   capture_output=True)


class _Tmp(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.src = os.path.join(self.tmp, "checkout")
        self.dest = os.path.join(self.tmp, "opt", "hydrocontrol")
        os.makedirs(os.path.dirname(self.dest))
        # Where other people's secrets live, for links to point at.
        self.secret = os.path.join(self.tmp, "home-secret")
        _write(self.secret, "secret")

    def tree(self):
        _write(os.path.join(self.src, "install.sh"), "#!/bin/sh\n", 0o775)
        _write(os.path.join(self.src, "hydroc", "__init__.py"), "", 0o664)
        _write(os.path.join(self.src, "hydroc", "server.py"), "# server\n")
        _write(os.path.join(self.src, "kbctrl", "kbctrl", "__init__.py"))
        _write(os.path.join(self.src, "uniwill-laptop", "Makefile"))

    def deploy(self):
        return deploy.deploy(self.src, self.dest, root=False)


@unittest.skipUnless(HAVE_GIT, "git not installed")
class FromACheckoutTest(_Tmp):

    def setUp(self):
        super().setUp()
        self.tree()
        _git(self.src, "init", "-q")
        _git(self.src, "add", "-A")
        _git(self.src, "commit", "-qm", "init")
        # After the commit: none of these is tracked.
        _write(os.path.join(self.src, "probe-dump.json"), "{}")
        _write(os.path.join(self.src, "hydroc", "__pycache__", "server.pyc"))
        os.makedirs(os.path.join(self.src, "kbctrl", "extractions"))
        os.symlink(self.secret, os.path.join(self.src, "kbctrl", "extractions",
                                             "117.ELUK"))

    def test_only_tracked_files_are_deployed(self):
        r = self.deploy()
        got = sorted(os.path.relpath(os.path.join(d, f), self.dest)
                     for d, _, fs in os.walk(self.dest) for f in fs)
        self.assertEqual(got, ["build.json", "hydroc/__init__.py",
                               "hydroc/server.py", "install.sh",
                               "kbctrl/kbctrl/__init__.py",
                               "uniwill-laptop/Makefile"])
        self.assertEqual(r.copied, 5)

    def test_nothing_is_writable_by_group_or_others(self):
        self.deploy()
        for d, dirs, files in os.walk(self.dest):
            for n in dirs + files:
                st = os.lstat(os.path.join(d, n))
                self.assertFalse(stat.S_ISLNK(st.st_mode), n)
                self.assertEqual(st.st_mode & 0o022, 0, n)
        self.assertEqual(os.stat(self.dest).st_mode & 0o777, 0o755)

    def test_the_execute_bit_is_kept_and_nothing_else(self):
        self.deploy()
        mode = lambda p: os.stat(os.path.join(self.dest, p)).st_mode & 0o777
        self.assertEqual(mode("install.sh"), 0o755)
        self.assertEqual(mode("hydroc/__init__.py"), 0o644)
        self.assertEqual(mode("hydroc"), 0o755)

    def test_the_build_is_stamped_since_there_is_no_git_in_opt(self):
        r = self.deploy()
        with open(os.path.join(self.dest, "build.json"), encoding="utf-8") as fh:
            stamp = json.load(fh)
        self.assertEqual(stamp, r.stamp)
        self.assertRegex(stamp["commit"], r"^[0-9a-f]{12}$")
        self.assertFalse(stamp["dirty"])
        self.assertEqual(stamp["source"], "deployed")

    def test_a_modified_tracked_file_marks_the_stamp_dirty(self):
        _write(os.path.join(self.src, "hydroc", "server.py"), "# changed\n")
        r = self.deploy()
        self.assertTrue(r.stamp["dirty"])
        with open(os.path.join(self.dest, "hydroc", "server.py")) as fh:
            self.assertEqual(fh.read(), "# changed\n")

    def test_a_tracked_symlink_is_skipped_and_reported(self):
        os.symlink(self.secret, os.path.join(self.src, "hydroc", "link.py"))
        _git(self.src, "add", "hydroc/link.py")
        r = self.deploy()
        self.assertIn(("hydroc/link.py", "symlink"), r.skipped)
        self.assertFalse(os.path.lexists(
            os.path.join(self.dest, "hydroc", "link.py")))

    def test_a_tracked_file_swapped_for_a_symlink_is_not_followed(self):
        """The race: listed as a file, a symlink by the time it is read."""
        p = os.path.join(self.src, "hydroc", "server.py")
        os.remove(p)
        os.symlink(self.secret, p)
        r = self.deploy()
        self.assertIn(("hydroc/server.py", "symlink"), r.skipped)
        self.assertFalse(os.path.lexists(
            os.path.join(self.dest, "hydroc", "server.py")))

    def test_a_directory_swapped_for_a_symlink_stops_the_deploy(self):
        shutil.rmtree(os.path.join(self.src, "hydroc"))
        elsewhere = os.path.join(self.tmp, "elsewhere")
        _write(os.path.join(elsewhere, "server.py"), "not ours")
        _write(os.path.join(elsewhere, "__init__.py"), "not ours")
        os.symlink(elsewhere, os.path.join(self.src, "hydroc"))
        with self.assertRaises(deploy.DeployError):
            self.deploy()
        self.assertFalse(os.path.exists(self.dest))

    def test_a_redeploy_replaces_the_old_copy_entirely(self):
        self.deploy()
        _git(self.src, "rm", "-q", "hydroc/server.py")
        _git(self.src, "commit", "-qm", "drop")
        self.deploy()
        self.assertFalse(os.path.exists(
            os.path.join(self.dest, "hydroc", "server.py")))
        self.assertTrue(os.path.isfile(os.path.join(self.dest, "install.sh")))
        # No stage or backup trees left beside it.
        self.assertEqual(os.listdir(os.path.dirname(self.dest)),
                         ["hydrocontrol"])

    def test_a_failed_deploy_leaves_the_previous_copy_alone(self):
        self.deploy()
        before = sorted(os.listdir(os.path.join(self.dest, "hydroc")))
        with mock.patch.object(deploy, "_copy_one",
                               side_effect=deploy.DeployError("boom")):
            with self.assertRaises(deploy.DeployError):
                self.deploy()
        self.assertEqual(sorted(os.listdir(os.path.join(self.dest, "hydroc"))),
                         before)
        self.assertEqual(os.listdir(os.path.dirname(self.dest)),
                         ["hydrocontrol"])

    def test_a_checkout_git_cannot_read_is_refused_not_copied_whole(self):
        with mock.patch.object(deploy, "_git",
                               side_effect=deploy.DeployError("no git")):
            with self.assertRaises(deploy.DeployError):
                self.deploy()
        self.assertFalse(os.path.exists(self.dest))


class FromABundleTest(_Tmp):
    """make-bundle.sh output: no git, already only what ships."""

    def setUp(self):
        super().setUp()
        self.tree()
        _write(os.path.join(self.src, "build.json"),
               json.dumps({"commit": "abc", "source": "bundle"}))
        _write(os.path.join(self.src, "hydroc", "__pycache__", "server.cpython.pyc"))
        os.symlink(self.secret, os.path.join(self.src, "hydroc", "link.py"))

    def test_regular_files_are_copied_and_its_stamp_kept(self):
        r = self.deploy()
        self.assertIsNone(r.stamp)
        with open(os.path.join(self.dest, "build.json")) as fh:
            self.assertEqual(json.load(fh)["commit"], "abc")
        self.assertTrue(os.path.isfile(os.path.join(self.dest, "hydroc", "server.py")))
        self.assertFalse(os.path.exists(os.path.join(self.dest, "hydroc", "__pycache__")))
        self.assertFalse(os.path.lexists(os.path.join(self.dest, "hydroc", "link.py")))
        self.assertIn(("hydroc/link.py", "symlink"), r.skipped)


class RefusalsTest(_Tmp):

    def setUp(self):
        super().setUp()
        self.tree()

    def test_a_symlink_at_the_destination_is_not_replaced(self):
        os.symlink(self.src, self.dest)
        with self.assertRaises(deploy.DeployError):
            self.deploy()
        self.assertTrue(os.path.islink(self.dest))

    def test_deploying_the_deployed_copy_onto_itself_is_refused(self):
        with self.assertRaises(deploy.DeployError):
            deploy.deploy(self.src, self.src, root=False)

    def test_something_that_is_not_hydrocontrol_is_refused(self):
        os.remove(os.path.join(self.src, "install.sh"))
        with self.assertRaises(deploy.DeployError):
            self.deploy()

    def test_as_root_a_parent_others_can_write_is_refused(self):
        with mock.patch.object(deploy.trust, "root_only", return_value=False), \
             mock.patch.object(deploy, "manifest") as listing:
            with self.assertRaises(deploy.DeployError):
                deploy.deploy(self.src, self.dest, root=True)
        listing.assert_not_called()

    def test_paths_that_climb_out_are_refused(self):
        fd = os.open(self.src, os.O_RDONLY | os.O_DIRECTORY)
        self.addCleanup(os.close, fd)
        for bad in ("../x", "a/../../x", "/etc/passwd", "a//b"):
            with self.assertRaises(deploy.DeployError, msg=bad):
                deploy.open_beneath(fd, bad)

    def test_git_runs_as_the_checkouts_owner_when_we_are_root(self):
        st = os.stat(self.src)
        with mock.patch.object(deploy.os, "geteuid", return_value=0), \
             mock.patch.object(deploy.os, "stat",
                               return_value=mock.Mock(st_uid=4242)):
            kw = deploy._as_owner(self.src)
        self.assertEqual(kw["user"], 4242)
        self.assertEqual(kw["extra_groups"], [])
        self.assertNotEqual(st.st_uid, 0)  # the tests themselves are not root


@unittest.skipUnless(HAVE_GIT and os.path.isdir(os.path.join(_ROOT, "hydroc")),
                     "needs this checkout and git")
class ThisCheckoutTest(unittest.TestCase):
    """Deploying the real tree gives what privileged_root() looks for."""

    def test_the_deployed_tree_has_what_the_window_checks(self):
        if not deploy.is_git_checkout(_ROOT):
            self.skipTest("not a git checkout")
        names = set(deploy.manifest(_ROOT))
        for need in ("install.sh", "hydroc/server.py", "hydroc/trust.py",
                     "kbctrl/kbctrl/hardware.py", "uniwill-laptop/dkms.conf",
                     "uniwill-laptop/Makefile"):
            self.assertIn(need, names)


class InstallerTest(unittest.TestCase):
    """install.sh points root at the copy, not the checkout."""

    def setUp(self):
        self.sh = _read("install.sh")

    def test_it_deploys_where_the_window_looks(self):
        m = re.search(r"^APP=(\S+)$", self.sh, re.M)
        self.assertIsNotNone(m)
        self.assertEqual(m.group(1), deploy.INSTALL_ROOT)
        self.assertIn("python3 -m hydroc.deploy", self.sh)

    def test_every_unit_and_the_launcher_use_the_copy(self):
        subs = re.findall(r'sed "s\|@INSTALL_DIR@\|([^|]+)\|g"', self.sh)
        self.assertEqual(len(subs), 2)  # system units, the user unit
        self.assertEqual(set(subs), {"$APP"})
        self.assertIn('export PYTHONPATH="$APP', self.sh)
        self.assertNotIn('export PYTHONPATH="$DIR', self.sh)

    def test_module_mode_ends_before_the_units_and_does_not_deploy(self):
        """Repair runs `install.sh --module` from the copy itself."""
        deploy_at = self.sh.index("python3 -m hydroc.deploy")
        guard = self.sh.rindex('if [[ "$MODE" != "--module" ]]', 0, deploy_at)
        self.assertLess(guard, deploy_at)
        self.assertLess(self.sh.index('"--module" ]] && { step "Module only'),
                        self.sh.index("Installing systemd units"))

    def test_the_units_take_their_path_from_the_installer(self):
        for name in os.listdir(os.path.join(_ROOT, "hydroc", "systemd")):
            if not name.endswith(".service"):
                continue
            unit = _read(os.path.join("hydroc", "systemd", name))
            for key in ("WorkingDirectory", "Environment=PYTHONPATH"):
                line = re.search(rf"^{key}=(.*)$", unit, re.M)
                self.assertIsNotNone(line, f"{name}: {key}")
                self.assertEqual(line.group(1), "@INSTALL_DIR@", name)


if __name__ == "__main__":
    unittest.main()
