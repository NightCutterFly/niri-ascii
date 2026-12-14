# Niri ASCII — Alpha Release Readiness & Post-Release Status (`v0.1.0-alpha.1`)

- **Audit Updated:** 2026-12-14
- **Published Alpha Release:** `v0.1.0-alpha.1` (GitHub Pre-Release, published `2026-12-13T22:46:51Z`, tag commit `2eb43af0f365efff34298a44622f578ec996a7f0`)
- **Current `main` HEAD:** `00684ee0912295c25015d631b5d3a3abbcb4f389` *(plus local uncommitted post-release P1/P2 hardening changes in working tree)*
- **Remote GitHub Actions CI:**
  - `v0.1.0-alpha.1` tag (`2eb43af`) — **PASS** (`Run #49174561642`)
  - `main` (`2eb43af`) — **PASS** (`Run #49174444315`)
  - `main` (`00684ee`) — **PASS** (`Run #49176517653`)
  - Local uncommitted post-release P1/P2 changes — verified locally only (not yet pushed to remote CI)
- **Overall Status:** **PUBLISHED ALPHA PRE-RELEASE (`v0.1.0-alpha.1`)** — automated CI and isolated mock suites are green; physical hardware items listed in `NOT TESTED` remain documented Alpha limitations.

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
| Rollback after error (`install.sh`, `update.sh`, `install-login.sh`) | **PASS** *(mock, bounded scope)* | `tests/test_install_mock.sh` PASS 5–8 (`apply.py` crash, invalid `niri validate`, mid-install trap): rolls back managed `~/.config/*` dirs **and** tracked user files in `~/.local/{bin,lib,share/applications}` and `~/.config/wireplumber/wireplumber.conf.d/51-usb-soft-mixer.conf`, restoring prior files and preserving unrelated user files. System packages, `input` group membership, and user media/cache directories are intentionally outside automatic rollback scope. Also verified: `tests/test_update_theme_backup.sh` (PASS) and `tests/test_install_login_restore.sh` PASS 6. |
| Niri config validation (`niri validate`) | **PASS** *(host + mock)* | Host `niri 26.04 (8ed0da4)` returned `config is valid`; invalid-config rollback verified in installer/updater mock tests. |
| SwayNC systemd lifecycle (`swaync-ctl.sh`) | **PASS** *(mock)* | `tests/test_swaync_lifecycle.sh` (4/4 PASS): iGPU drop-in generation, idempotent start, rogue duplicate termination & restart, clean stop. |
| GPU holder detection (`gpu_handles.py`, `gpu_detect.py`, `gpu-switch-daemon.py`) | **PASS** *(mock)* | `tests/test_gpu_handles.py` (8/8 OK) & `tests/test_gpu_detect_and_daemon.py` (9/9 OK): PCI BDF/vendor IDs (`0x10de`, `0x1002`, `0x8086`, `0x1af4`), DRM render nodes, `/dev/nvidia*`, UID 0, PID races, incomplete inspection never reports free. |
| Safe dGPU disconnect & backend install (`gpu_page.py`, `install-gpu-policy.sh`, `gpu-power-state.sh`, `gpu_power_fsm.py`) | **PASS** *(production script + FSM mocks)* | Production execution path `gpu_page.py -> install-gpu-policy.sh / gpu-power-state.sh` verified via `tests/test_gpu_backend_install.py` (9/9 OK) and `tests/test_gpu_power_state_mock.sh` (14/14 PASS: full `sleep`/`wake`/repeat `wake`, busy process, incomplete scan, PCI audio function, `rmmod` & PCI-remove failure recovery, exact service state restoration). Read-only inspection/FSM model verified via `tests/test_gpu_power_lifecycle.py` (13/13 OK). |
| Backlight control (`backlight_ctl.py`, `backlight-ctl.sh`) | **PASS** *(mock)* | `tests/test_backlight_ctl.py` (9/9 OK): `amdgpu`, `intel`, `acpi`, `nvidia_wmi` (`actual_brightness=0` handled safely), priority & override, read-only/missing/write-error/unconfirmed change detection. |
| Battery charge limit (`battery_ctl.py`, `battery.sh`, `battery-popup.py`) | **PASS** *(mock)* | `tests/test_battery_ctl.py` (7/7 OK): dynamic `/sys/class/power_supply/*` discovery (`BAT0`, `BAT1`, multi-battery, peripheral ignored), range/permission checks, read-back verification. |
| ASCII Lock build & clipping (`ascii_core.c`, `ascii_lock.c`, `build.sh`) | **PASS** *(native + ASan/UBSan)* | `bash config/ascii-lock/build.sh` built executable `ascii_core.so` and `ascii-lock` cleanly with zero untracked git artifacts; `tests/test_ascii_core_clipping.c` 14/14 PASS under ASan + UBSan. |
| Greetd integration (`install-login.sh`) | **PASS** *(mock)* | `tests/test_install_login_restore.sh` (7/7 PASS): interactive decline, SDDM, GDM + reinstall manifest preservation, TTY/no-DM, existing Greetd, mid-install failure rollback, safe refusal without manifest. |
| Debug report redaction (`niri-debug-report`) | **PASS** | `tests/test_debug_report_redaction.py` (20/20 PASS): `0600` mode, IPv4/IPv6 (incl. trailing colon/brackets/comma), URLs, UUID, Bearer, JSON secrets, hostname/username redaction. |
| Static checks (`bash -n`, `py_compile`, `shellcheck`, `git diff --check`) | **PASS** | All shell scripts pass `bash -n`, all `.py` files pass `py_compile`, 16 main & test scripts pass `shellcheck` with 0 warnings, `git diff --check` clean. |
| Documentation & install instructions consistency | **PASS** | `README.md`, `RELEASE_NOTES.md`, `CHANGELOG.md`, `KNOWN_ISSUES.md`, `RELEASE_READINESS.md`, `THIRD_PARTY_NOTICES.md`, `install.sh`, and Theme Hub UI are aligned on `v0.1.0-alpha.1`, experimental opt-in Greetd (with backup/rollback caveats), rollback scope, and known limitations. |
| Git tag & published GitHub Pre-Release (`v0.1.0-alpha.1`) | **PASS** | Tag `v0.1.0-alpha.1` (`2eb43af`) and GitHub Pre-Release are published (`2026-12-13T22:46:51Z`); `README.md` Quick Install `--branch v0.1.0-alpha.1` resolves to the published tag. |
| Third-party media provenance (`config/rofi/images/`) | **PASS** *(caveat noted)* | Unreferenced `*.pnm` and unverified `anime.jpg` removed; `anime-rofi.jpg` replaced with original procedural geometric banner. Remaining 16 `adi1090x/rofi` upstream images are documented with per-file provenance caveat in `THIRD_PARTY_NOTICES.md`. |
| Theme Hub GUI & live theme switching | **NOT TESTED** | Python modules compile cleanly, but interactive GTK4/Adwaita UI flows and visual theme switching were not interactively exercised in this audit. |
| Live Eww panel & Rofi launcher | **NOT TESTED** | Scripts pass syntax checks, but live Wayland Eww rendering and Rofi launcher interaction were not interactively verified in this audit. |
| SwayNC on real hybrid AMD + NVIDIA hardware (ASUS TUF A15) | **NOT TESTED** | Mock systemd lifecycle passed, but live hardware confirmation that SwayNC avoids NVIDIA `renderD129` on ASUS TUF A15 was not re-run in this audit. |
| Real hardware dGPU disconnect / Runtime D3 (0 W) | **NOT TESTED** | Verified only via mocks; real laptop PCI remove/rescan and power draw require physical hardware testing. |
| Real hardware backlight on ASUS TUF A15 (`nvidia_wmi_ec_backlight`) | **NOT TESTED** | Software controller verified via mocks; physical panel brightness response on FA506NCQ requires live hardware confirmation. |
| Live ASCII Lock (`ext-session-lock-v1` + PAM) & real Greetd reboot | **NOT TESTED** | Native compilation and mock install/restore passed; live session lock/unlock and rebooting into `greetd.service` were not executed. |
| USB audio soft-mixer (`51-usb-soft-mixer.conf`) on physical USB headset | **NOT TESTED** | Config format and installer/updater hooks verified; live playback below 50% volume on physical USB DAC (e.g. Fifine A6) not tested in this audit. |
| Project uninstall | **NOT TESTED / N/A** | No dedicated `uninstall.sh` exists. Recovery relies on `~/.config-backup-*`, release-tag rollback (`git checkout --detach <tag> && ./update.sh --no-pull`), and `sudo ~/.config/ascii-lock/install-login.sh --restore`. |
| Remote GitHub Actions CI run | **PASS** *(for published tag & `main`)* | Remote CI passed on `v0.1.0-alpha.1` (`#49174561642`), `main@2eb43af` (`#49174444315`), and `main@00684ee` (`#49176517653`). Uncommitted local post-release P1/P2 fixes have been verified locally only until pushed. |

---

## 2. Executed Verification Summary (Local Run on 2026-12-14)

All commands exited `0`:
- `tests/test_debug_report_redaction.py` — **20/20 PASS**
- `tests/test_gpu_handles.py` — **8/8 OK**
- `tests/test_gpu_power_lifecycle.py` — **13/13 OK** *(read-only inspection / FSM model)*
- `tests/test_gpu_backend_install.py` — **9/9 OK** *(backend detection, install/idempotency, false-success prevention)*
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
- `tests/test_gpu_power_state_mock.sh` — **14/14 PASS** *(production `gpu-power-state.sh` full sleep/wake/recovery/PCI-audio/service-restoration lifecycle)*
- `tests/test_swaync_lifecycle.sh` — **4/4 PASS**
- `bash -n` (all shell scripts), `python3 -m py_compile` (all `.py`), `shellcheck` (16 scripts), `git diff --check`, host `niri validate` — **OK**

---

## 3. Release Metadata Audit

- **Version:** Consistent across `README.md`, `CHANGELOG.md`, and `KNOWN_ISSUES.md` (`0.1.0-alpha.1` / `v0.1.0-alpha.1`).
- **License:** `LICENSE` (`GNU GPL-3.0-only`), `README.md`, and `THIRD_PARTY_NOTICES.md` agree on `GPL-3.0-only`.
- **CI (`.github/workflows/ci.yml`):** Triggers on `push` to `main`, `push` of `v*` tags, and `pull_request` to `main`. Runs all Python, C (ASan/UBSan + native build), updater, installer, Greetd, GPU power-state, SwayNC, syntax, and ShellCheck checks without error masking.
- **Recovery Instructions:** Documented consistently in `README.md`, `KNOWN_ISSUES.md`, `install.sh`, `update.sh`, and `install-login.sh` (`~/.config-backup-*`, `git checkout --detach <tag> && ./update.sh --no-pull`, `sudo ~/.config/ascii-lock/install-login.sh --restore` / `--restore-dm <unit|none>`).

---

## 4. Post-Release Status & Remaining Follow-Ups

1. **Completed for `v0.1.0-alpha.1`:** Unverified `anime.jpg` / `*.pnm` media cleaned up, changes committed to `main`, remote GitHub Actions CI passed (`#49174444315`, `#49174561642`, `#49176517653`), and tag + Pre-Release `v0.1.0-alpha.1` published.
2. **Pending push of post-release P1/P2 hardening:** Local working tree contains GPU backend detection/installation fixes (`test_gpu_backend_install.py`), production `gpu-power-state.sh` PCI-audio/recovery/service-restoration fixes (`test_gpu_power_state_mock.sh` 14/14), and documentation alignment — verify remote CI once committed and pushed.
3. **Hardware validation backlog (`NOT TESTED`):** Live verification on physical hardware (ASUS TUF A15 SwayNC GPU binding, real PCI dGPU disconnect/0 W, `nvidia_wmi_ec_backlight`, physical USB headset `< 50%` volume, and live Greetd reboot/restore) remains open and should be tracked before `v0.1.0-alpha.2` / Beta.
