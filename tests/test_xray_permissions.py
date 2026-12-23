#!/usr/bin/env python3
"""Regression tests for Prompt 4: Xray secret config permissions and sanitized UI metadata."""

from __future__ import annotations

import importlib.util
import io
import json
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
UPDATER_PATH = REPO_ROOT / "config" / "theme-hub" / "xray-sub-update.py"


def _load_updater():
    spec = importlib.util.spec_from_file_location("xray_sub_update_perm_test", UPDATER_PATH)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["xray_sub_update_perm_test"] = mod
    spec.loader.exec_module(mod)
    return mod


upd = _load_updater()

SAMPLE_UUID = "11111111-2222-3333-4444-555555555555"
SAMPLE_PBK = "SECRET_PUBLIC_KEY_MATERIAL"
SAMPLE_SID = "deadbeefcafebabe"

SAMPLE_CFG = {
    "inbounds": [
        {"protocol": "socks", "port": 10808},
        {"protocol": "http", "port": 10809},
    ],
    "outbounds": [
        {
            "protocol": "vless",
            "settings": {
                "vnext": [
                    {
                        "address": "node.example.com",
                        "port": 443,
                        "users": [{"id": SAMPLE_UUID, "encryption": "none"}],
                    }
                ]
            },
            "streamSettings": {
                "network": "tcp",
                "security": "reality",
                "realitySettings": {
                    "serverName": "example.com",
                    "publicKey": SAMPLE_PBK,
                    "shortId": SAMPLE_SID,
                },
            },
        }
    ],
}


class XrayPermissionsTests(unittest.TestCase):
    def test_no_world_readable_chmod_for_config_or_backup(self):
        src = UPDATER_PATH.read_text(encoding="utf-8")
        self.assertNotIn("os.chmod(CONFIG_PATH, 0o644)", src)
        self.assertNotIn("os.chmod(tmp_path, 0o644)", src)
        self.assertIn("_chmod_xray_secret", src)

    def test_validate_and_apply_and_rollback_keep_secrets_private(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cfg_p = root / "config.json"
            bak_p = root / "config.json.bak"
            st_p = root / "last-status.json"
            cfg_p.write_text(json.dumps(SAMPLE_CFG), encoding="utf-8")

            ok_proc = subprocess.CompletedProcess([], 0, "", "")
            with (
                mock.patch.object(upd, "CONFIG_PATH", cfg_p),
                mock.patch.object(upd, "BACKUP_PATH", bak_p),
                mock.patch.object(upd, "STATUS_PATH", st_p),
                mock.patch.object(upd, "SUB_URL_FILE", root / "subscription.url"),
                mock.patch("subprocess.run", return_value=ok_proc),
            ):
                upd.validate_and_apply_config(SAMPLE_CFG, restart=False)
                self.assertEqual(stat.S_IMODE(cfg_p.lstat().st_mode) & 0o007, 0)
                self.assertEqual(stat.S_IMODE(bak_p.lstat().st_mode) & 0o007, 0)

                rc = upd.cmd_rollback()
                self.assertEqual(rc, 0)
                self.assertEqual(stat.S_IMODE(cfg_p.lstat().st_mode) & 0o007, 0)

    def test_write_status_and_check_without_config_read_no_secrets_leaked(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cfg_p = root / "config.json"
            bak_p = root / "config.json.bak"
            st_p = root / "last-status.json"
            nc_p = root / "nodes-cache.json"
            cfg_p.write_text(json.dumps(SAMPLE_CFG), encoding="utf-8")
            bak_p.write_text(json.dumps(SAMPLE_CFG), encoding="utf-8")

            with (
                mock.patch.object(upd, "CONFIG_PATH", cfg_p),
                mock.patch.object(upd, "BACKUP_PATH", bak_p),
                mock.patch.object(upd, "STATUS_PATH", st_p),
                mock.patch.object(upd, "NODES_CACHE_PATH", nc_p),
                mock.patch.object(upd, "SUB_URL_FILE", root / "subscription.url"),
            ):
                upd.write_status_file("OK", {}, healthy=True, latency_ms=42.0, cfg=SAMPLE_CFG)
                st_txt = st_p.read_text(encoding="utf-8")
                self.assertNotIn(SAMPLE_UUID, st_txt)
                self.assertNotIn(SAMPLE_PBK, st_txt)
                self.assertNotIn(SAMPLE_SID, st_txt)

                # Simulate non-root UI user unable to read 0640 root:xray config.json
                cfg_p.chmod(0o000)
                try:
                    buf = io.StringIO()
                    ok_proc = subprocess.CompletedProcess([], 0, "", "")
                    with (
                        mock.patch("subprocess.run", return_value=ok_proc),
                        mock.patch.object(upd, "probe_live_proxy", return_value=(True, 42.0)),
                        mock.patch("sys.stdout", buf),
                    ):
                        rc = upd.cmd_check()
                    self.assertEqual(rc, 0)
                    out_txt = buf.getvalue()
                    self.assertNotIn(SAMPLE_UUID, out_txt)
                    self.assertNotIn(SAMPLE_PBK, out_txt)
                    self.assertNotIn(SAMPLE_SID, out_txt)
                    data = json.loads(out_txt)
                    self.assertEqual(data["http_port"], 10809)
                    self.assertEqual(data["socks_port"], 10808)
                    self.assertEqual(data["current_outbound"]["address"], "node.example.com")
                    self.assertEqual(data["current_outbound"]["uuid_short"], "11111111…5555")
                finally:
                    cfg_p.chmod(0o600)


if __name__ == "__main__":
    unittest.main()
