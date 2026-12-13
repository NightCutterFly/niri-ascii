# Niri ASCII — Alpha Release Readiness Audit (`v0.1.0-alpha.1`)

- **Audit Date:** 2026-12-14
- **Target Version:** `v0.1.0-alpha.1` (Pre-Release / Alpha)
- **Git HEAD:** `47374560b1f87c1a85c029e757bb8c8310f9cb77` (`main`, with 22 modified files and 7 untracked files/directories in local working tree)
- **Existing Git Tags:** None (`v0.1.0-alpha.1` has **not** been created yet)
- **Overall Verdict:** **READY FOR ALPHA PRE-RELEASE (`v0.1.0-alpha.1`)** *(after committing, verifying green remote CI, and tagging `v0.1.0-alpha.1`; real-hardware items listed in `NOT TESTED` remain documented Alpha limitations)*

---

## 1. Feature & Verification Matrix

Each area is strictly classified by **actual executed evidence** in this audit:
- **PASS** — executed and verified in this audit (mock/isolated vs. host explicitly noted).
- **FAIL** — defect or release blocker present right now.
- **NOT TESTED** — not verified on live desktop/hardware in this audit (not promoted to PASS based on code inspection alone).

| Area | Status | Evidence / Notes |
| :--- | :---: | :--- |
| Clean install (`install.sh`) | **PASS** *(mock)* | `tests/test_install_mock.sh` PASS 1, 2, 8: dependency preflight aborts before modifying `~/.config`; isolated fresh install succeeds; failed first-time install cleans up incomplete managed dirs. Bare-metal Arch/CachyOS install not re-run. |
| Repeated install (`install.sh`) | **PASS** *(mock)* | `tests/test_install_mock.sh` PASS 3: unique backup dir created, Theme Hub JSON state and `themes/99-wallpaper.json` preserved. |
| In-place update (`update.sh`) | **PASS** *(mock)* | `tests/test_update_ascii_lock_marker.sh` (3/3 PASS) & `tests/test_update_theme_backup.sh` (PASS): persistent ASCII Lock build marker retries after failed build; `theme.kdl` backed up before `apply.py`. |
| Rollback after error (`install.sh`, `update.sh`, `install-login.sh`) | **PASS** *(mock)* | `tests/test_install_mock.sh` PASS 5, 6, 7, 8 (`apply.py` crash, invalid `niri validate`, mid-install trap); `tests/test_update_theme_backup.sh` PASS; `tests/test_install_login_restore.sh` PASS 6. Unrelated `~/.config` files preserved. |
| Niri config validation (`niri validate`) | **PASS** *(host + mock)* | Host `niri 26.04 (8ed0da4)` returned `config is valid`; invalid-config rollback verified in installer/updater mock tests. |
| SwayNC systemd lifecycle (`swaync-ctl.sh`) | **PASS** *(mock)* | `tests/test_swaync_lifecycle.sh` (4/4 PASS): iGPU drop-in generation, idempotent start, rogue duplicate termination & restart, clean stop. |
| GPU holder detection (`gpu_handles.py`, `gpu_detect.py`, `gpu-switch-daemon.py`) | **PASS** *(mock)* | `tests/test_gpu_handles.py` (8/8 OK) & `tests/test_gpu_detect_and_daemon.py` (9/9 OK): PCI BDF/vendor IDs (`0x10de`, `0x1002`, `0x8086`, `0x1af4`), DRM render nodes, `/dev/nvidia*`, UID 0, PID races, incomplete inspection never reports free. |
| Safe dGPU disconnect (`gpu_power_fsm.py`, `gpu-power-state.sh`) | **PASS** *(mock)* | `tests/test_gpu_power_lifecycle.py` (13/13 OK) & `tests/test_gpu_power_state_mock.sh` (5/5 PASS): 8-state FSM, PCI audio function check, recovery on `rmmod`/`remove`/reconnect errors, ASUS ACPI `dgpu_disable` distinction, incomplete inspection refusal. |
| Backlight control (`backlight_ctl.py`, `backlight-ctl.sh`) | **PASS** *(mock)* | `tests/test_backlight_ctl.py` (9/9 OK): `amdgpu`, `intel`, `acpi`, `nvidia_wmi` (`actual_brightness=0` handled safely), priority & override, read-only/missing/write-error/unconfirmed change detection. |
| Battery charge limit (`battery_ctl.py`, `battery.sh`, `battery-popup.py`) | **PASS** *(mock)* | `tests/test_battery_ctl.py` (7/7 OK): dynamic `/sys/class/power_supply/*` discovery (`BAT0`, `BAT1`, multi-battery, peripheral ignored), range/permission checks, read-back verification. |
| ASCII Lock build & clipping (`ascii_core.c`, `ascii_lock.c`, `build.sh`) | **PASS** *(native + ASan/UBSan)* | `bash config/ascii-lock/build.sh` built executable `ascii_core.so` and `ascii-lock` cleanly with zero untracked git artifacts; `tests/test_ascii_core_clipping.c` 14/14 PASS under ASan + UBSan. |
| Greetd integration (`install-login.sh`) | **PASS** *(mock)* | `tests/test_install_login_restore.sh` (7/7 PASS): interactive decline, SDDM, GDM + reinstall manifest preservation, TTY/no-DM, existing Greetd, mid-install failure rollback, safe refusal without manifest. |
| Debug report redaction (`niri-debug-report`) | **PASS** | `tests/test_debug_report_redaction.py` (20/20 PASS): `0600` mode, IPv4/IPv6 (incl. trailing colon/brackets/comma), URLs, UUID, Bearer, JSON secrets, hostname/username redaction. |
| Static checks (`bash -n`, `py_compile`, `shellcheck`, `git diff --check`) | **PASS** | All shell scripts pass `bash -n`, all `.py` files pass `py_compile`, 16 main & test scripts pass `shellcheck` with 0 warnings, `git diff --check` clean. |
| Documentation & install instructions consistency | **PASS** | `README.md`, `CHANGELOG.md`, `KNOWN_ISSUES.md`, `THIRD_PARTY_NOTICES.md`, `install.sh`, and Theme Hub UI are aligned on `v0.1.0-alpha.1`, opt-in experimental Greetd, rollback scope, and known limitations. |
| Git cleanliness & release tag `v0.1.0-alpha.1` | **FAIL** | Working tree has 22 modified + 7 untracked files/dirs; tag `v0.1.0-alpha.1` does not exist yet (`README.md` Quick Install references `--branch v0.1.0-alpha.1`). |
| Third-party media provenance (`config/rofi/images/`) | **PASS** *(caveat noted)* | Unreferenced `*.pnm` and unverified `anime.jpg` removed; `anime-rofi.jpg` replaced with original procedural geometric banner. Remaining 16 `adi1090x/rofi` upstream images are documented with per-file provenance caveat in `THIRD_PARTY_NOTICES.md`. |
| Theme Hub GUI & live theme switching | **NOT TESTED** | Python modules compile cleanly, but interactive GTK4/Adwaita UI flows and visual theme switching were not interactively exercised in this audit. |
| Live Eww panel & Rofi launcher | **NOT TESTED** | Scripts pass syntax checks, but live Wayland Eww rendering and Rofi launcher interaction were not interactively verified in this audit. |
| SwayNC on real hybrid AMD + NVIDIA hardware (ASUS TUF A15) | **NOT TESTED** | Mock systemd lifecycle passed, but live hardware confirmation that SwayNC avoids NVIDIA `renderD129` on ASUS TUF A15 was not re-run in this audit. |
| Real hardware dGPU disconnect / Runtime D3 (0 W) | **NOT TESTED** | Verified only via mocks; real laptop PCI remove/rescan and power draw require physical hardware testing. |
| Real hardware backlight on ASUS TUF A15 (`nvidia_wmi_ec_backlight`) | **NOT TESTED** | Software controller verified via mocks; physical panel brightness response on FA506NCQ requires live hardware confirmation. |
| Live ASCII Lock (`ext-session-lock-v1` + PAM) & real Greetd reboot | **NOT TESTED** | Native compilation and mock install/restore passed; live session lock/unlock and rebooting into `greetd.service` were not executed. |
| USB audio soft-mixer (`51-usb-soft-mixer.conf`) on physical USB headset | **NOT TESTED** | Config format and installer/updater hooks verified; live playback below 50% volume on physical USB DAC (e.g. Fifine A6) not tested in this audit. |
| Project uninstall | **NOT TESTED / N/A** | No dedicated `uninstall.sh` exists. Recovery relies on `~/.config-backup-*`, release-tag rollback (`git checkout --detach <tag> && ./update.sh --no-pull`), and `sudo ~/.config/ascii-lock/install-login.sh --restore`. |
| Remote GitHub Actions CI run | **NOT TESTED** | Full CI workflow was executed locally and passed, but remote Ubuntu runner execution has not yet run on the uncommitted working tree. |

---

## 2. Executed Verification Summary (Local Run on 2026-12-14)

All commands exited `0`:
- `tests/test_debug_report_redaction.py` — **20/20 PASS**
- `tests/test_gpu_handles.py` — **8/8 OK**
- `tests/test_gpu_power_lifecycle.py` — **13/13 OK**
- `tests/test_gpu_detect_and_daemon.py` — **9/9 OK**
- `tests/test_battery_ctl.py` — **7/7 OK**
- `tests/test_backlight_ctl.py` — **9/9 OK**
- `tests/test_ascii_core_clipping.c` (ASan + UBSan) — **14/14 PASS**
- `bash config/ascii-lock/build.sh` — **OK** (`ascii_core.so` & `ascii-lock` executable, no untracked files left)
- `telegram-prefer-webkit41.c` build — **OK**
- `tests/test_update_ascii_lock_marker.sh` — **3/3 PASS**
- `tests/test_update_theme_backup.sh` — **1/1 PASS**
- `tests/test_install_mock.sh` — **8/8 PASS**
- `tests/test_install_login_restore.sh` — **7/7 PASS**
- `tests/test_gpu_power_state_mock.sh` — **5/5 PASS**
- `tests/test_swaync_lifecycle.sh` — **4/4 PASS**
- `bash -n` (all shell scripts), `python3 -m py_compile` (all `.py`), `shellcheck` (16 scripts), `git diff --check`, host `niri validate` — **OK**

---

## 3. Release Metadata Audit

- **Version:** Consistent across `README.md`, `CHANGELOG.md`, and `KNOWN_ISSUES.md` (`0.1.0-alpha.1` / `v0.1.0-alpha.1`).
- **License:** `LICENSE` (`GNU GPL-3.0-only`), `README.md`, and `THIRD_PARTY_NOTICES.md` agree on `GPL-3.0-only`.
- **CI (`.github/workflows/ci.yml`):** Triggers on `push` to `main`, `push` of `v*` tags, and `pull_request` to `main`. Runs all Python, C (ASan/UBSan + native build), updater, installer, Greetd, GPU power-state, SwayNC, syntax, and ShellCheck checks without error masking.
- **Recovery Instructions:** Documented consistently in `README.md`, `KNOWN_ISSUES.md`, `install.sh`, `update.sh`, and `install-login.sh` (`~/.config-backup-*`, `git checkout --detach <tag> && ./update.sh --no-pull`, `sudo ~/.config/ascii-lock/install-login.sh --restore` / `--restore-dm <unit|none>`).

---

## 4. Blocking Items Before Publishing `v0.1.0-alpha.1`

1. **Media cleanup completed:** Unreferenced `anime.pnm`, `background.pnm`, `background1.pnm` and unverified `anime.jpg` were removed; `anime-rofi.jpg` was replaced with an original procedural geometric banner. Remaining 16 upstream `adi1090x/rofi` stock images are noted in `THIRD_PARTY_NOTICES.md`.
2. **Commit & verify remote CI:** Commit the audited local changes to `main`, push, and confirm `.github/workflows/ci.yml` passes on GitHub Actions.
3. **Create tag `v0.1.0-alpha.1` & publish Pre-Release:** Only after CI is green on `main`, create and push tag `v0.1.0-alpha.1` so the `README.md` Quick Install command (`git clone --branch v0.1.0-alpha.1 ...`) resolves cleanly.
4. *(Recommended before or immediately after Alpha tag)* **Live hardware smoke-test on ASUS TUF A15 & USB headset:** Verify SwayNC GPU binding, dGPU sleep, backlight, and USB audio `< 50%` volume on real hardware and update `KNOWN_ISSUES.md` with observed results.
