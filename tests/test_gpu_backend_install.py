#!/usr/bin/env python3
"""Regression tests for GPU backend detection, installation, idempotency, and error handling."""

import os
import stat
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
THEME_HUB_DIR = REPO_ROOT / "config" / "theme-hub"
sys.path.insert(0, str(THEME_HUB_DIR))

# Stub GTK4/Adwaita when running in headless CI without GTK4/Adw typelibs
_need_gi_stub = False
try:
    import gi  # noqa: F401
    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
except (ImportError, ValueError):
    _need_gi_stub = True

if _need_gi_stub:
    gi_stub = types.ModuleType("gi")
    gi_stub.require_version = lambda *_a, **_kw: None
    repo_stub = types.ModuleType("gi.repository")
    for _mod_name in ("Adw", "Gdk", "Gio", "GLib", "Gtk", "Pango"):
        setattr(repo_stub, _mod_name, mock.MagicMock())
    gi_stub.repository = repo_stub
    sys.modules["gi"] = gi_stub
    sys.modules["gi.repository"] = repo_stub

import gpu_page
import gpu_power_fsm


class TestGpuBackendDetectionAndApply(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.gpu_script = self.root / "usr/local/bin/gpu-power-state.sh"
        self.policy_conf = self.root / "etc/gpu-power-policy.conf"
        self.pm_conf = self.root / "etc/modprobe.d/nvidia-pm.conf"
        self.handles_dst = self.root / "usr/local/share/niri-ascii/gpu_handles.py"
        self.installer = THEME_HUB_DIR / "install-gpu-policy.sh"

    def tearDown(self):
        self.tmp.cleanup()

    def _make_ready_files(self):
        self.gpu_script.parent.mkdir(parents=True, exist_ok=True)
        self.gpu_script.write_text("#!/usr/bin/env bash\n# gpu-power-policy.conf\nexit 0\n", encoding="utf-8")
        self.gpu_script.chmod(0o755)
        self.policy_conf.parent.mkdir(parents=True, exist_ok=True)
        self.policy_conf.write_text("MODE=auto\nTDP_WATTS=0\n", encoding="utf-8")
        self.pm_conf.parent.mkdir(parents=True, exist_ok=True)
        self.pm_conf.write_text("options nvidia NVreg_PreserveVideoMemoryAllocations=1\n", encoding="utf-8")
        self.handles_dst.parent.mkdir(parents=True, exist_ok=True)
        self.handles_dst.write_text("#!/usr/bin/env python3\n", encoding="utf-8")

    def test_1_clean_install_backend_missing(self):
        st = gpu_page.check_gpu_backend_status(
            gpu_script=self.gpu_script,
            policy_conf=self.policy_conf,
            pm_conf=self.pm_conf,
            handles_dst=self.handles_dst,
            patch_script=self.installer,
        )
        self.assertEqual(st.state, "not_installed")
        self.assertTrue(st.installer_available)

        # Non-executable file also counts as not_installed
        self.gpu_script.parent.mkdir(parents=True, exist_ok=True)
        self.gpu_script.write_text("#!/usr/bin/env bash\n", encoding="utf-8")
        self.gpu_script.chmod(0o644)
        st_noexec = gpu_page.check_gpu_backend_status(
            gpu_script=self.gpu_script,
            policy_conf=self.policy_conf,
            pm_conf=self.pm_conf,
            handles_dst=self.handles_dst,
            patch_script=self.installer,
        )
        self.assertEqual(st_noexec.state, "not_installed")

    def test_2_backend_installed_but_needs_setup(self):
        self._make_ready_files()
        # Case A: script lacks policy support
        self.gpu_script.write_text("#!/usr/bin/env bash\necho legacy\n", encoding="utf-8")
        st_a = gpu_page.check_gpu_backend_status(
            gpu_script=self.gpu_script,
            policy_conf=self.policy_conf,
            pm_conf=self.pm_conf,
            handles_dst=self.handles_dst,
            patch_script=self.installer,
        )
        self.assertEqual(st_a.state, "needs_setup")
        self.assertIn("gpu-power-policy.conf", st_a.detail)

        # Case B: script has policy support, but /etc/gpu-power-policy.conf missing
        self._make_ready_files()
        self.policy_conf.unlink()
        st_b = gpu_page.check_gpu_backend_status(
            gpu_script=self.gpu_script,
            policy_conf=self.policy_conf,
            pm_conf=self.pm_conf,
            handles_dst=self.handles_dst,
            patch_script=self.installer,
        )
        self.assertEqual(st_b.state, "needs_setup")

        # Case C: nvidia-pm.conf has PreserveVideoMemoryAllocations=0
        self._make_ready_files()
        self.pm_conf.write_text("options nvidia NVreg_PreserveVideoMemoryAllocations=0\n", encoding="utf-8")
        st_c = gpu_page.check_gpu_backend_status(
            gpu_script=self.gpu_script,
            policy_conf=self.policy_conf,
            pm_conf=self.pm_conf,
            handles_dst=self.handles_dst,
            patch_script=self.installer,
        )
        self.assertEqual(st_c.state, "needs_setup")
        self.assertIn("VRAM", st_c.detail)

    def test_3_backend_fully_ready(self):
        self._make_ready_files()
        st = gpu_page.check_gpu_backend_status(
            gpu_script=self.gpu_script,
            policy_conf=self.policy_conf,
            pm_conf=self.pm_conf,
            handles_dst=self.handles_dst,
            patch_script=self.installer,
        )
        self.assertEqual(st.state, "ready")

    def test_4_backend_check_failed_on_os_error(self):
        self._make_ready_files()
        with mock.patch.object(Path, "read_text", side_effect=PermissionError("denied")):
            st = gpu_page.check_gpu_backend_status(
                gpu_script=self.gpu_script,
                policy_conf=self.policy_conf,
                pm_conf=self.pm_conf,
                handles_dst=self.handles_dst,
                patch_script=self.installer,
            )
        self.assertEqual(st.state, "check_failed")
        self.assertIn("denied", st.detail)

    def test_5_switch_fails_when_backend_missing(self):
        with (
            mock.patch.object(gpu_page, "GPU_SCRIPT", self.gpu_script),
            mock.patch.object(gpu_page, "POLICY_CONF", self.policy_conf),
            mock.patch.object(gpu_page, "PM_CONF", self.pm_conf),
            mock.patch.object(gpu_page, "GPU_HANDLES_DST", self.handles_dst),
            mock.patch.object(gpu_page, "_run_helper") as mock_pk,
        ):
            ok, msg = gpu_page._write_policy_and_apply("force-off", 0, action="sleep")
        self.assertFalse(ok)
        self.assertIn("не установлен", msg)
        mock_pk.assert_not_called()

    def test_6_installer_failure_reports_error(self):
        with mock.patch.object(gpu_page, "_run_helper", return_value=(False, "pkexec: auth failed")):
            ok, msg = gpu_page.install_gpu_backend(
                patch_script=self.installer,
                gpu_script=self.gpu_script,
                policy_conf=self.policy_conf,
                pm_conf=self.pm_conf,
                handles_dst=self.handles_dst,
            )
        self.assertFalse(ok)
        self.assertIn("auth failed", msg)

        # Even if pkexec exits 0, if files are still not ready, install_gpu_backend must fail
        with mock.patch.object(gpu_page, "_run_helper", return_value=(True, "done")):
            ok2, msg2 = gpu_page.install_gpu_backend(
                patch_script=self.installer,
                gpu_script=self.gpu_script,
                policy_conf=self.policy_conf,
                pm_conf=self.pm_conf,
                handles_dst=self.handles_dst,
            )
        self.assertFalse(ok2)
        self.assertIn("не готов", msg2)

    def test_7_real_switch_error_and_false_success_prevention(self):
        self._make_ready_files()
        with (
            mock.patch.object(gpu_page, "GPU_SCRIPT", self.gpu_script),
            mock.patch.object(gpu_page, "POLICY_CONF", self.policy_conf),
            mock.patch.object(gpu_page, "PM_CONF", self.pm_conf),
            mock.patch.object(gpu_page, "GPU_HANDLES_DST", self.handles_dst),
        ):
            # Case A: pkexec / gpu-power-state.sh fails
            with mock.patch.object(gpu_page, "_run_helper", return_value=(False, "gpu-power: held by swaync")):
                ok, msg = gpu_page._write_policy_and_apply("force-off", 0, action="sleep")
            self.assertFalse(ok)
            self.assertIn("swaync", msg)

            # Case B: pkexec exits 0 (policy written), but GPU is still IN_USE -> must NOT report success
            fake_busy = gpu_power_fsm.GpuPowerSnapshot(state=gpu_power_fsm.GpuPowerState.IN_USE)
            with (
                mock.patch.object(gpu_page, "_run_helper", return_value=(True, "")),
                mock.patch.object(gpu_power_fsm, "inspect_dgpu_state", return_value=fake_busy),
            ):
                ok_b, msg_b = gpu_page._write_policy_and_apply("force-off", 0, action="sleep")
            self.assertFalse(ok_b)
            self.assertIn("In Use", msg_b)

            # Case C: sleep succeeds and GPU actually reaches PCI_DEVICE_REMOVED -> returns True
            fake_off = gpu_power_fsm.GpuPowerSnapshot(state=gpu_power_fsm.GpuPowerState.PCI_DEVICE_REMOVED)
            with (
                mock.patch.object(gpu_page, "_run_helper", return_value=(True, "")),
                mock.patch.object(gpu_power_fsm, "inspect_dgpu_state", return_value=fake_off),
            ):
                ok_c, _ = gpu_page._write_policy_and_apply("force-off", 0, action="sleep")
            self.assertTrue(ok_c)

    def test_8_real_install_gpu_policy_script_and_idempotency(self):
        systemd_dir = self.root / "etc/systemd/system"
        udev_dir = self.root / "etc/udev/rules.d"
        env = os.environ.copy()
        env.update({
            "GPU_POLICY_TARGET": str(self.gpu_script),
            "GPU_POLICY_CONF": str(self.policy_conf),
            "GPU_POLICY_PM_CONF": str(self.pm_conf),
            "GPU_POLICY_SHARE_DIR": str(self.handles_dst.parent),
            "GPU_POLICY_SYSTEMD_DIR": str(systemd_dir),
            "GPU_POLICY_UDEV_DIR": str(udev_dir),
            "GPU_POLICY_SKIP_ROOT_CHECK": "1",
            "GPU_POLICY_SKIP_SYSTEMCTL": "1",
        })
        # First run on clean isolated root
        r1 = subprocess.run(["bash", str(self.installer)], env=env, capture_output=True, text=True)
        self.assertEqual(r1.returncode, 0, msg=r1.stderr + r1.stdout)
        self.assertTrue(self.gpu_script.is_file())
        self.assertTrue(bool(self.gpu_script.stat().st_mode & stat.S_IXUSR))
        self.assertTrue(self.policy_conf.is_file())
        self.assertTrue(self.pm_conf.is_file())
        self.assertTrue(self.handles_dst.is_file())
        self.assertTrue((systemd_dir / "gpu-power-apply.service").is_file())
        self.assertTrue((systemd_dir / "gpu-power-apply.timer").is_file())
        udev_rule = udev_dir / "99-gpu-power.rules"
        self.assertTrue(udev_rule.is_file())
        self.assertIn('ATTR{type}=="Mains"', udev_rule.read_text(encoding="utf-8"))

        # Backend status must now be "ready"
        st = gpu_page.check_gpu_backend_status(
            gpu_script=self.gpu_script,
            policy_conf=self.policy_conf,
            pm_conf=self.pm_conf,
            handles_dst=self.handles_dst,
            patch_script=self.installer,
        )
        self.assertEqual(st.state, "ready", msg=st.detail)

        # Customize user policy, then re-run installer -> must be idempotent and keep custom policy
        self.policy_conf.write_text("MODE=force-off\nTDP_WATTS=65\n", encoding="utf-8")
        r2 = subprocess.run(["bash", str(self.installer)], env=env, capture_output=True, text=True)
        self.assertEqual(r2.returncode, 0, msg=r2.stderr + r2.stdout)
        self.assertIn("MODE=force-off", self.policy_conf.read_text(encoding="utf-8"))
        self.assertIn("TDP_WATTS=65", self.policy_conf.read_text(encoding="utf-8"))

    def test_9_gpu_policy_helper_fails_when_backend_missing(self):
        helper = THEME_HUB_DIR / "gpu-policy-helper.sh"
        env = os.environ.copy()
        env.update({
            "GPU_POLICY_CONF": str(self.policy_conf),
            "GPU_POWER_SCRIPT": str(self.gpu_script),  # does not exist
        })
        self.policy_conf.parent.mkdir(parents=True, exist_ok=True)
        r = subprocess.run(["bash", str(helper), "force-off", "sleep"], env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 127)
        self.assertIn("не установлен", r.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
