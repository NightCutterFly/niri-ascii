#!/usr/bin/env python3
"""Unit tests for the redaction logic embedded in niri-debug-report."""

from pathlib import Path
import getpass
import os
import re
import socket
import stat
import subprocess
import sys
import tempfile


REPO_ROOT = Path(__file__).resolve().parent.parent
REPORT_SCRIPT = REPO_ROOT / "niri-debug-report"


def extract_python_sanitizer(script_path: Path) -> str:
    content = script_path.read_text(encoding="utf-8")
    match = re.search(
        r"python3 - \"\$RAW_TMP\" \"\$OUT\" <<'PY'\n(.*?)\nPY\b",
        content,
        flags=re.DOTALL,
    )
    if not match:
        raise RuntimeError(f"Could not locate embedded Python sanitizer in {script_path}")
    return match.group(1)


def run_sanitizer(sample_text: str) -> tuple[str, int]:
    code = extract_python_sanitizer(REPORT_SCRIPT)
    with tempfile.TemporaryDirectory() as tmpdir:
        raw_path = Path(tmpdir) / "raw.txt"
        out_path = Path(tmpdir) / "out.txt"
        raw_path.write_text(sample_text, encoding="utf-8")
        proc = subprocess.run(
            [sys.executable, "-c", code, str(raw_path), str(out_path)],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            raise AssertionError(f"Sanitizer failed (rc={proc.returncode}): {proc.stderr}")
        mode = stat.S_IMODE(os.stat(out_path).st_mode)
        return out_path.read_text(encoding="utf-8"), mode


def main() -> int:
    user = getpass.getuser()
    host = socket.gethostname()
    home = str(Path.home())

    sample = "\n".join(
        [
            f"home_path={home}/.config/niri/config.kdl",
            f"log_user=session opened for {user} on {host}",
            "ipv4_public=203.0.113.42",
            "ipv4_local=127.0.0.1",
            "ipv4_any=0.0.0.0",
            "ipv6_full=2001:0db8:85a3:0000:0000:8a2e:0370:7334",
            "ipv6_compressed=fe80::1ff:fe23:4567:890a",
            "ipv6_loopback=::1",
            "ipv6_trailing_colon=from 2001:db8::1: Connection refused",
            "ipv6_brackets=connect [2001:db8::2] failed",
            "ipv6_comma=peers: 2001:db8::3, 2001:db8::4",
            "url_https=https://example.com/sub/secret-token-123?foo=bar",
            "url_vless=vless://11111111-2222-3333-4444-555555555555@198.51.100.7:443?pbk=abc#node",
            "uuid_val=550e8400-e29b-41d4-a716-446655440000",
            "auth_header=Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.supersecret.sig",
            'json_secrets={"password": "mySecretPassword!", "token": "tok_live_999", "private_key": "-----BEGIN KEY-----"}',
        ]
    )

    redacted, mode = run_sanitizer(sample)

    checks = [
        ("output mode 0600", mode == 0o600),
        ("home path redacted", home not in redacted and "/home/<USER>/.config/niri/config.kdl" in redacted),
        ("username redacted", user not in redacted),
        ("hostname redacted", host not in redacted),
        ("IPv4 public redacted", "203.0.113.42" not in redacted and "ipv4_public=<IP_REDACTED>" in redacted),
        ("IPv4 127.0.0.1 preserved", "ipv4_local=127.0.0.1" in redacted),
        ("IPv4 0.0.0.0 preserved", "ipv4_any=0.0.0.0" in redacted),
        ("IPv6 full redacted", "2001:0db8:85a3:0000:0000:8a2e:0370:7334" not in redacted and "ipv6_full=<IP6_REDACTED>" in redacted),
        ("IPv6 compressed redacted", "fe80::1ff:fe23:4567:890a" not in redacted and "ipv6_compressed=<IP6_REDACTED>" in redacted),
        ("IPv6 ::1 preserved", "ipv6_loopback=::1" in redacted),
        ("IPv6 trailing colon", "2001:db8::1" not in redacted and "from <IP6_REDACTED>: Connection refused" in redacted),
        ("IPv6 in brackets", "2001:db8::2" not in redacted and "connect [<IP6_REDACTED>] failed" in redacted),
        ("IPv6 after comma", "2001:db8::3" not in redacted and "2001:db8::4" not in redacted and "peers: <IP6_REDACTED>, <IP6_REDACTED>" in redacted),
        ("HTTPS URL redacted", "example.com" not in redacted and "url_https=<URL_REDACTED>" in redacted),
        ("VLESS URL redacted", "198.51.100.7" not in redacted and "url_vless=<URL_REDACTED>" in redacted),
        ("UUID redacted", "550e8400-e29b-41d4-a716-446655440000" not in redacted and "uuid_val=<UUID>" in redacted),
        ("Bearer token redacted", "supersecret" not in redacted and "Bearer <REDACTED>" in redacted),
        ("JSON password redacted", "mySecretPassword!" not in redacted and '"password": "<REDACTED>"' in redacted),
        ("JSON token redacted", "tok_live_999" not in redacted and '"token": "<REDACTED>"' in redacted),
        ("JSON private_key redacted", "-----BEGIN KEY-----" not in redacted and '"private_key": "<REDACTED>"' in redacted),
    ]

    failed = [name for name, ok in checks if not ok]
    for name, ok in checks:
        print(f"{'PASS' if ok else 'FAIL'}: {name}")

    if failed:
        print("\nRedacted output:\n" + redacted)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
