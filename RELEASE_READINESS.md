# Release Readiness Report — Niri ASCII `v0.1.0-alpha.1`

**Date:** 2026-12-13
**Target Release:** `v0.1.0-alpha.1`

---

## 1. Final Verdict

**`READY WITH DOCUMENTED LIMITATIONS`**

All local static checks, ShellCheck diagnostics, Python compilation checks, debug-report redaction tests, ASan/UBSan C clipping tests, native C builds, updater regression tests, and isolated mock installer tests pass with zero errors. The verdict is **READY WITH DOCUMENTED LIMITATIONS** (rather than unconditional `READY FOR ALPHA`) because live-host / VM clean installation, real hybrid GPU switching, live PAM/Wayland session-lock execution, remote GitHub Actions cloud execution of the latest uncommitted changes, and per-file media license verification of bundled Rofi images (`config/rofi/images/`) have not been executed in this session and remain manual maintainer verifications.

---

## 2. Changes Made

| File | Reason |
|---|---|
| `README.md` | Aligned all 6 layout names with `config/theme-hub/i18n.py`; removed unshipped `repo_builder.py` claim; updated Greetd section and Quick Install to reflect Greetd being disabled in Alpha and `install.sh` preflight/backup behavior; pinned Quick Install to `v0.1.0-alpha.1` and documented tag upgrade/rollback flow. |
| `CHANGELOG.md` | Updated `[0.1.0-alpha.1] - Unreleased` to accurately reflect Greetd being disabled in Alpha, `Mod + Alt + L` lockscreen keybind, and all Alpha hardening fixes (`draw_particle_band`, atomic `build.sh`, preflight, persistent build marker, `theme.kdl` & `99-wallpaper.json` backups, CI). |
| `KNOWN_ISSUES.md` | Fixed lockscreen keybind (`Mod + Alt + L`); added explicit hybrid GPU hardware-dependence note and rollback scope (dotfiles only, not packages/drivers). |
| `THIRD_PARTY_NOTICES.md` | Completed third-party inventory: documented `adi1090x/rofi` (GPL-3.0, modifications & source redistribution), Wayland/wlroots XML & generated bindings (MIT/Expat), original Niri ASCII components, and explicitly flagged `config/rofi/images/` (`anime.jpg`, `anime-rofi.jpg`, `user.jpeg`, etc.) for manual media license verification. |
| `config/ascii-lock/install-login.sh` | Fixed lockscreen shortcut reference (`Mod+L` → `Mod+Alt+L`) in the Alpha refusal notice. |
| `install.sh` | Made `BACKUP_DIR` unique per PID (`-$$`), backed up symlinks/non-dir entries before replacement, and added an `EXIT` trap (`cleanup_install`) to clean up `$KEEP_TMP` and print exact recovery instructions pointing to `$BACKUP_DIR` if installation fails midway. |
| `update.sh` | Added `sync_repo_tree()` to block pulling over dirty working trees, keep detached release tags pinned (never silently switching to `main`), and preserve `--no-pull` and developer `main` fast-forward workflows. |
| `telegram-prefer-webkit41.c` | Added a NULL guard after `dlsym(RTLD_NEXT, "dlopen")` before calling `real_dlopen`. |
| `.github/workflows/ci.yml` | Added `git diff --check`, Telegram WebKit shim compilation check, updater regression tests (`test_update_ascii_lock_marker.sh`, `test_update_theme_backup.sh`), installer mock tests (`test_install_mock.sh`), and expanded ShellCheck coverage to test scripts; verified triggers for `push` (`main` + `tags: ['v*']`) and `pull_request` (`main`). |
| `tests/test_install_mock.sh` *(new)* | Isolated mock test suite covering missing dependencies/unsupported distro, fresh install, repeated install with unique backups & `state.json`/`99-wallpaper.json` preservation & backup restoration, compilation failure handling, and mid-install failure recovery trap. |
| `RELEASE_NOTES.md` *(new)* | Complete pre-release draft for `v0.1.0-alpha.1` with Alpha disclaimer, supported distros, dependencies, layouts, utilities, installation/rollback instructions, disabled Greetd note, and bug reporting instructions. |
| `RELEASE_READINESS.md` *(updated)* | Final pre-release audit report with exact commands, verified results, remaining risks, manual actions, and Git status. |

---

## 3. Tests Executed

| Test | Exact Command | Status | Actual Result & Limitations |
|---|---|---|---|
| Whitespace / diff check | `git diff --check` | **PASS** | Exit 0, no whitespace errors or conflict markers. |
| Bash syntax (all scripts) | `find . -maxdepth 4 \( -name '*.sh' -o -name 'niri-debug-report' -o -name 'gpu-run' -o -name 'xbox360-run' \) -print0 \| sort -z \| while IFS= read -r -d '' f; do bash -n "$f"; done` | **PASS** | Exit 0 across all shell scripts. Syntax check only. |
| ShellCheck | `shellcheck install.sh update.sh niri-debug-report gpu-run xbox360-run config/ascii-lock/build.sh config/ascii-lock/install-login.sh config/theme-hub/gpu-policy-helper.sh tests/test_install_mock.sh tests/test_update_ascii_lock_marker.sh tests/test_update_theme_backup.sh` | **PASS** | Exit 0, 0 warnings/errors. |
| Python syntax | `python3 -m py_compile $(find . -name '*.py' -not -path './.git/*' \| sort)` | **PASS** | Exit 0 across all `.py` files. Compile-time syntax check only. |
| Debug report redaction | `python3 tests/test_debug_report_redaction.py` | **PASS** | 20/20 checks passed (IPv4, IPv6 incl. trailing colon/brackets/comma, URL, UUID, Bearer, JSON secrets, username, hostname, mode `0600`). |
| Updater ASCII Lock marker | `bash tests/test_update_ascii_lock_marker.sh` | **PASS** | 3/3 stages passed (failed build preserves old binary & marker; retry succeeds & updates marker; third run skips). Isolated temp dir. |
| Updater `theme.kdl` backup/rollback | `bash tests/test_update_theme_backup.sh` | **PASS** | Original `theme.kdl` backed up before `apply.py` and restored on failed `niri validate`. Isolated mock `python3`/`niri`. |
| Installer mock suite | `bash tests/test_install_mock.sh` | **PASS** | 5/5 scenarios passed (missing deps/unsupported distro, fresh install, repeated install + backup/restore + `99-wallpaper.json`, failed compilation, mid-install trap). Isolated mock binaries; does not test real `pacman`/AUR. |
| ASCII Core clipping (ASan + UBSan) | `gcc -std=gnu17 -O1 -g -fno-omit-frame-pointer -fsanitize=address,undefined -Wall -Wextra -Wno-unused-function -Iconfig/ascii-lock tests/test_ascii_core_clipping.c config/ascii-lock/wlr-screencopy-protocol.c -o /tmp/test_ascii_core_clipping -lwayland-client -lm && /tmp/test_ascii_core_clipping` | **PASS** | 14/14 boundary/corner clipping cases passed with 0 ASan/UBSan errors. |
| Native ASCII Lock full build | `bash config/ascii-lock/build.sh && test -s config/ascii-lock/ascii_core.so && test -x config/ascii-lock/ascii_core.so && test -s config/ascii-lock/ascii-lock && test -x config/ascii-lock/ascii-lock` | **PASS** | Both binaries built atomically, non-empty, executable, and ignored by `.gitignore`. |
| Telegram WebKit shim build | `gcc -shared -fPIC -O2 -Wall -Wextra telegram-prefer-webkit41.c -o /tmp/telegram-prefer-webkit41.so -ldl && test -s /tmp/telegram-prefer-webkit41.so` | **PASS** | Built cleanly with 0 warnings. |
| Remote GitHub Actions CI | GitHub Actions workflow `.github/workflows/ci.yml` | **NOT RUN** | Local changes are uncommitted/unpushed; remote runner verification requires push + tag. |

---

## 4. Remaining Risks (Unverified Scenarios)

- **Mock-based installer verification vs. real clean VM install:** `tests/test_install_mock.sh` verifies installer logic in an isolated `HOME` with mock commands. A full end-to-end installation on a clean Arch Linux / CachyOS VM with live `pacman` and `paru`/`yay` has **not** been run in this session.
- **Real hybrid GPU switching:** Runtime NVIDIA/AMD/Intel dGPU power management (`gpu-policy-helper.sh`, `gpu-switch-daemon.py`, `gpu-run`) depends on kernel/driver/firmware behavior and has **not** been tested on multiple hardware configurations here.
- **PAM and live Wayland session-lock behavior:** `ascii-lock` was compiled and its particle clipping tested under ASan/UBSan, but live `ext-session-lock-v1` locking, `wlr-screencopy`, and PAM authentication were **not** exercised in a live Wayland session during this audit.
- **Actual GitHub Actions execution:** The updated `.github/workflows/ci.yml` has **not** yet executed on GitHub's `ubuntu-latest` runners (requires maintainer commit & push).
- **Bundled Rofi image provenance:** Individual licenses for images in `config/rofi/images/` (`anime.jpg`, `anime-rofi.jpg`, `user.jpeg`, etc.) are not documented per-file upstream and are flagged in `THIRD_PARTY_NOTICES.md`.

---

## 5. Manual Actions Required

1. **Review all local diffs** (`git diff`) and new files (`RELEASE_NOTES.md`, `RELEASE_READINESS.md`, `tests/test_install_mock.sh`).
2. **Verify or replace `config/rofi/images/` media** (especially `anime.jpg`, `anime-rofi.jpg`, `user.jpeg`) if strict media-license provenance is required before public distribution.
3. **Commit and push** the hardening changes to `main` and verify that GitHub Actions CI passes on `ubuntu-latest`.
4. **Optionally run a clean Arch/CachyOS VM install** and live Wayland `ascii-lock` (`Mod + Alt + L`) smoke test.
5. **Create and push the annotated tag `v0.1.0-alpha.1`**, confirm the tag CI run is green, and publish the GitHub Pre-Release using `RELEASE_NOTES.md`.

---

## 6. Git Status

- **Current branch:** `main` (tracking `origin/main`)
- **Current HEAD commit:** `feb7c51` (`chore: finalize alpha release preparation`)
- **Working tree clean:** **No** (uncommitted hardening changes present, as required by rules — no commit, push, or tag was performed)
- **Modified files:**
  - `.github/workflows/ci.yml`
  - `CHANGELOG.md`
  - `KNOWN_ISSUES.md`
  - `README.md`
  - `THIRD_PARTY_NOTICES.md`
  - `config/ascii-lock/install-login.sh`
  - `install.sh`
  - `telegram-prefer-webkit41.c`
  - `update.sh`
- **Untracked files:**
  - `RELEASE_NOTES.md`
  - `RELEASE_READINESS.md`
  - `tests/test_install_mock.sh`
