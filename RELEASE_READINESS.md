# Niri ASCII — Alpha Release Readiness & Audit Status (`v0.1.0-alpha.3`)

- **Audit Updated:** 2026-12-31
- **Previous Published Release:** `v0.1.0-alpha.2` (GitHub Pre-Release)
- **Target Release:** `v0.1.0-alpha.3` *(prepared locally on `main`; **NOT pushed, NOT tagged, NOT published** — awaiting explicit confirmation)*
- **Remote GitHub Actions CI:** Pending push of `v0.1.0-alpha.3` commits to `origin/main`
- **Overall Status:** **READY FOR LOCAL REVIEW / ALPHA.3 PRE-RELEASE** — all 19 Python suites (normal + headless `no-gi` + headless `no-gtk4`), all 6 Bash mock suites, C ASan/UBSan clipping tests, native `ascii-lock` build, ShellCheck (0 warnings across repo), and host `niri validate` passed locally. Physical hardware items remain honestly classified as `NOT TESTED`.

---

## 1. Feature & Verification Matrix

Each area is classified strictly by **actual executed evidence**:
- **PASS** — executed and verified in this audit (mock/isolated vs. host explicitly noted).
- **FAIL** — defect or release blocker present right now.
- **NOT TESTED** — requires live interactive/physical hardware verification (not promoted to PASS from code inspection).

| Area | Status | Evidence / Notes |
| :--- | :---: | :--- |
| Clean & repeated install (`install.sh`, `bootstrap.sh`) | **PASS** *(mock)* | `tests/test_install_mock.sh` (8/8 PASS): preflight aborts before modifying `~/.config`; fresh install succeeds; repeated install creates unique backup and preserves Theme Hub JSON state (`gpu-hw.json`, `capture-state.json`, `99-wallpaper.json`) and Rofi state (`top-apps.json`, `hud-launcher.json`, `launcher-mode.json`, `custom/`). `bootstrap.sh` provides one-command GitHub install; `install.sh` auto-bootstraps `paru`/`yay`/`rust` for `eww` & `mpvpaper`. |
| In-place update (`update.sh`) | **PASS** *(mock)* | `tests/test_update_ascii_lock_marker.sh` (3/3 PASS) & `tests/test_update_theme_backup.sh` (2/2 PASS): persistent ASCII Lock build marker retries after failed build; `theme.kdl` backed up before `apply.py`; `icon-templates/*.svg` and `icon-templates-ascii/*.svg` synced properly. |
| Rollback after error (`install.sh`, `update.sh`, `install-login.sh`) | **PASS** *(mock, bounded scope)* | `tests/test_install_mock.sh` PASS 5–8 (`apply.py` crash, invalid `niri validate`, mid-install trap): rolls back managed `~/.config/*` dirs and tracked user files in `~/.local/{bin,lib,share/applications}` and `~/.config/wireplumber/wireplumber.conf.d/51-usb-soft-mixer.conf`. System packages, `input` group membership, and media/cache folders remain outside rollback scope. |
| Privileged helper isolation & security | **PASS** *(mock/static)* | `tests/test_privileged_helper.py` (19/19 OK, incl. `lenovo-conservation`), `tests/test_root_helper_isolation.py` (9/9 OK), `tests/test_ascii_lock_pam.py` (5/5 OK), `tests/test_xray_permissions.py` (3/3 OK), `tests/test_xray_https.py` (4/4 OK), `tests/test_firewall_nftables.py` (2/2 OK), `tests/test_gamepad_led_udev.py` (2/2 OK), `tests/test_tmp_hygiene.py` (2/2 OK), `tests/test_i18n_keys.py` (2/2 OK). |
| Primary Display, Bar Scaling, Launcher & Win+P modes | **PASS** *(mock/unit)* | `tests/test_primary_display.py` (8/8 OK, incl. hotplug signature caching), `tests/test_bar_and_launcher.py` (7/7 OK), `tests/test_hud_launcher.py` (4/4 OK). |
| Headless Ubuntu CI compatibility (no `gi` / no Gtk 4.0 typelib) | **PASS** *(simulated)* | All 19 `tests/test_*.py` suites executed successfully under both blocked `gi` import and `gi` stub raising `ValueError: Namespace Gtk not available`. |
| Niri config validation (`niri validate`) | **PASS** *(host)* | Host `niri validate` returned `config is valid`. |
| SwayNC systemd lifecycle (`swaync-ctl.sh`) | **PASS** *(mock)* | `tests/test_swaync_lifecycle.sh` (4/4 PASS). |
| GPU backend install, lifecycle & holder detection | **PASS** *(production script + FSM mocks)* | `tests/test_gpu_backend_install.py` (9/9 OK), `tests/test_gpu_power_state_mock.sh` (14/14 PASS), `tests/test_gpu_power_lifecycle.py` (13/13 OK), `tests/test_gpu_handles.py` (8/8 OK), `tests/test_gpu_detect_and_daemon.py` (9/9 OK). |
| Backlight & Battery charge limit (incl. Lenovo) | **PASS** *(mock)* | `tests/test_backlight_ctl.py` (11/11 OK, incl. enabled-connector priority & raw target for `brightnessctl`), `tests/test_battery_ctl.py` (9/9 OK, incl. Lenovo `ideapad_acpi` `conservation_mode`). |
| ASCII Lock build & clipping (`ascii_core.c`, `ascii_lock.c`, `build.sh`) | **PASS** *(native + ASan/UBSan)* | `bash config/ascii-lock/build.sh` built executable `ascii_core.so` & `ascii-lock` cleanly with clean `git status --short config/ascii-lock/`; `tests/test_ascii_core_clipping.c` (14/14 PASS under ASan + UBSan); `telegram-prefer-webkit41.c` built cleanly. |
| Greetd integration (`install-login.sh`) | **PASS** *(mock)* | `tests/test_install_login_restore.sh` (7/7 PASS). |
| Debug report redaction (`niri-debug-report`) | **PASS** | `tests/test_debug_report_redaction.py` (18/18 OK). |
| Static checks (`bash -n`, `py_compile`, AST, `shellcheck`, `git diff --check`) | **PASS** | Zero errors/warnings across CI scripts and `shellcheck -S warning` on all repo `.sh` files; zero duplicate dict keys or `__import__("time")` calls; `git diff --check` clean. |
| Background process optimizations | **PASS** *(code + sync)* | Consolidated duplicate Eww watchdogs, replaced `ls -t` and `grep` forks with pure Bash, added D-Bus `arg0namespace` filter, cached `niri-workspaces.py` output order & `display-failsafe.py` topology signature, switched `gpu-switch-daemon.py` to `udevadm monitor`. |
| Live desktop interactive QA (Theme Hub, Eww, HUD Launcher, scaling `2.0x`) | **NOT TESTED** | Verified via unit/mock tests and static checks; interactive multi-monitor / scale switching QA remains a manual check. |
| Real hardware dGPU disconnect / Runtime D3 (0 W) | **NOT TESTED** | Verified only via mocks; requires physical laptop PCI remove/rescan testing. |
| Real hardware backlight (`nvidia_wmi_ec_backlight`) & SwayNC iGPU binding | **NOT TESTED** | Software controllers verified via mocks; live ASUS TUF A15 panel & GPU binding confirmation pending. |
| Live ASCII Lock/Screensaver (`ext-session-lock-v1` + PAM) & real Greetd reboot | **NOT TESTED** | Native build & mock install/restore passed; live PAM unlock and Greetd reboot not re-executed in this audit. |
| USB audio soft-mixer (`51-usb-soft-mixer.conf`) on physical USB headset | **NOT TESTED** | Live playback `< 50%` volume on physical USB DAC not tested in this audit. |
| Remote GitHub Actions CI run (`v0.1.0-alpha.3`) | **NOT TESTED** | Will run automatically once user approves pushing `main` and tag `v0.1.0-alpha.3`. |

---

## 2. Executed Local Verification Summary (2026-12-31)

- `python3 -m unittest discover -s tests -p 'test_*.py'` — **128/128 OK**
- Individual execution of all 19 `tests/test_*.py` — **PASS** (normal, `no-gi`, and `no-gtk4` typelib modes)
- `tests/test_update_ascii_lock_marker.sh` — **3/3 PASS**
- `tests/test_update_theme_backup.sh` — **2/2 PASS**
- `tests/test_install_mock.sh` — **8/8 PASS**
- `tests/test_install_login_restore.sh` — **7/7 PASS**
- `tests/test_gpu_power_state_mock.sh` — **14/14 PASS**
- `tests/test_swaync_lifecycle.sh` — **4/4 PASS**
- `tests/test_ascii_core_clipping.c` (ASan + UBSan) — **14/14 PASS**
- `bash config/ascii-lock/build.sh` — **OK** (clean git status)
- `telegram-prefer-webkit41.c` shared library build — **OK**
- `bash -n`, `python3 -m py_compile`, AST check, `shellcheck` (CI list + `-S warning` repo-wide), `git diff --check`, host `niri validate` — **OK**
