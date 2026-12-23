#!/usr/bin/env python3
"""Regression tests for Prompt 5: HTTPS-only Xray subscriptions, redirect guard, and size cap."""

from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest import mock
import urllib.error
import urllib.request

REPO_ROOT = Path(__file__).resolve().parent.parent
UPDATER_PATH = REPO_ROOT / "config" / "theme-hub" / "xray-sub-update.py"


def _load_updater():
    spec = importlib.util.spec_from_file_location("xray_sub_update_https_test", UPDATER_PATH)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["xray_sub_update_https_test"] = mod
    spec.loader.exec_module(mod)
    return mod


upd = _load_updater()


class XrayHttpsSubscriptionTests(unittest.TestCase):
    def test_validate_subscription_url(self):
        self.assertEqual(upd.validate_subscription_url("https://sub.example.com/list"), "https://sub.example.com/list")
        with self.assertRaises(ValueError) as ctx:
            upd.validate_subscription_url("http://sub.example.com/list")
        self.assertIn("http://", str(ctx.exception))
        with self.assertRaises(ValueError):
            upd.validate_subscription_url("file:///etc/passwd")

    def test_redirect_handler_blocks_downgrade_to_http(self):
        handler = upd._HttpsOnlyRedirectHandler()
        req = urllib.request.Request("https://sub.example.com/list")
        with self.assertRaises(urllib.error.HTTPError):
            handler.redirect_request(req, None, 302, "Found", {}, "http://evil.example.com/sub")
        with self.assertRaises(urllib.error.HTTPError):
            handler.redirect_request(req, None, 302, "Found", {}, "file:///etc/passwd")

        # HTTPS -> HTTPS redirect is allowed
        next_req = handler.redirect_request(req, None, 302, "Found", {}, "https://cdn.example.com/sub")
        self.assertEqual(next_req.full_url, "https://cdn.example.com/sub")

    def test_fetch_subscription_rejects_oversized_response(self):
        oversized = b"A" * (upd.MAX_SUB_BYTES + 10)

        class _FakeResp:
            def __enter__(self):
                return self

            def __exit__(self, *_a):
                return False

            def read(self, n=-1):
                return oversized[:n] if n >= 0 else oversized

        class _FakeOpener:
            def open(self, _req, timeout=15):
                return _FakeResp()

        with mock.patch("urllib.request.build_opener", return_value=_FakeOpener()):
            with self.assertRaises(RuntimeError) as ctx:
                upd.fetch_subscription("https://sub.example.com/big")
        self.assertIn("лимит", str(ctx.exception))

    def test_cmd_save_settings_and_cmd_sync_reject_http_url(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            sub_f = root / "subscription.url"
            st_f = root / "last-status.json"
            env_f = root / "subscription.env"
            sub_f.write_text("http://legacy.example.com/sub\n", encoding="utf-8")

            with (
                mock.patch.object(upd, "SUB_URL_FILE", sub_f),
                mock.patch.object(upd, "STATUS_PATH", st_f),
                mock.patch.object(upd, "ENV_FILE", env_f),
                mock.patch.object(upd, "CONFIG_PATH", root / "missing.json"),
                mock.patch.object(upd, "probe_live_proxy", return_value=(False, float("inf"))),
                mock.patch.object(upd, "fetch_valid_nodes") as m_fetch,
            ):
                rc_sync = upd.cmd_sync(force_from_sub=True)
                self.assertEqual(rc_sync, 1)
                m_fetch.assert_not_called()
                self.assertIn("http://", st_f.read_text(encoding="utf-8"))

                args = types.SimpleNamespace(
                    sync_mode="adapt",
                    auto_failover="1",
                    keep_fragment="0",
                    node_filter="",
                    timer="",
                    sub_url="http://legacy.example.com/new",
                )
                rc_save = upd.cmd_save_settings(args)
                self.assertEqual(rc_save, 1)


if __name__ == "__main__":
    unittest.main()
