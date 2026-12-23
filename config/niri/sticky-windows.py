#!/usr/bin/env python3
"""
Sticky / Pinned Floating Windows для Niri (закрепление окон на всех рабочих столах).

Режимы запуска:
  sticky-windows.py daemon  — фоновый демон (EventStream Niri, 0% CPU в простое)
  sticky-windows.py toggle  — закрепить/открепить активное окно (хоткей Mod+S)
  sticky-windows.py status  — показать список закреплённых окон

Возможности:
  - Любое плавающее окно Picture-in-Picture (Firefox «Картинка в картинке»,
    YouTube PiP, Chromium/Zen PiP) закрепляется автоматически, пока пользователь
    сам не открепит его через Mod+S.
  - Любое другое окно можно закрепить/открепить по Mod+S (если окно было в
    тайлинге — автоматически переводится в floating).
  - При переключении рабочего стола переносит закреплённые окна мгновенно по
    Unix-сокету Niri с focus=false (не перехватывает фокус с нового стола).
  - Учитывает мониторы: на многомониторной системе окно следует за столами
    только своего монитора.
"""

import fcntl
import glob
import json
import os
from pathlib import Path
import re
import signal
import socket
import subprocess
import sys
import time

CACHE_DIR = Path.home() / ".cache"
STATE_PATH = CACHE_DIR / "niri-sticky.json"
LOCK_PATH = CACHE_DIR / "niri-sticky.lock"

PIP_TITLE_RE = re.compile(
    r"^(картинка в картинке|picture[- ]in[- ]picture)$",
    re.IGNORECASE,
)


def is_pip_window(win: dict) -> bool:
    if not win.get("is_floating"):
        return False
    title = (win.get("title") or "").strip()
    return bool(PIP_TITLE_RE.match(title))


def find_niri_socket() -> str | None:
    s = os.environ.get("NIRI_SOCKET")
    if s and os.path.exists(s):
        return s
    runtime = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    socks = sorted(
        glob.glob(os.path.join(runtime, "niri*.sock")),
        key=lambda p: os.path.getmtime(p) if os.path.exists(p) else 0,
        reverse=True,
    )
    return socks[0] if socks else None


def niri_ipc(payload) -> dict | None:
    sock_path = find_niri_socket()
    if not sock_path:
        return None
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(0.4)
            s.connect(sock_path)
            s.sendall((json.dumps(payload) + "\n").encode("utf-8"))
            s.shutdown(socket.SHUT_WR)
            chunks = []
            while True:
                data = s.recv(65536)
                if not data:
                    break
                chunks.append(data)
        raw = b"".join(chunks).decode("utf-8", errors="replace").strip()
        return json.loads(raw) if raw else None
    except Exception:
        return None


def load_state() -> tuple[set[int], set[int]]:
    pinned: set[int] = set()
    unpinned_auto: set[int] = set()
    if STATE_PATH.is_file():
        try:
            data = json.loads(STATE_PATH.read_text(encoding="utf-8"))
            pinned = {int(x) for x in data.get("pinned", [])}
            unpinned_auto = {int(x) for x in data.get("unpinned_auto", [])}
        except Exception:
            pass
    return pinned, unpinned_auto


def save_state(pinned: set[int], unpinned_auto: set[int]) -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = STATE_PATH.with_name(f".{STATE_PATH.name}.tmp.{os.getpid()}")
    payload = {
        "pinned": sorted(pinned),
        "unpinned_auto": sorted(unpinned_auto),
    }
    try:
        tmp.write_text(json.dumps(payload, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(tmp, STATE_PATH)
    except OSError:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def notify(title: str, body: str) -> None:
    try:
        subprocess.Popen(
            ["notify-send", "-t", "1600", "-r", "9411", title, body],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            start_new_session=True,
        )
    except OSError:
        pass


def cmd_toggle() -> int:
    fw_resp = niri_ipc("FocusedWindow")
    win = (fw_resp or {}).get("Ok", {}).get("FocusedWindow") if isinstance(fw_resp, dict) else None
    if not isinstance(win, dict) or "id" not in win:
        notify("Закрепление окна", "Нет активного окна")
        return 1

    wid = int(win["id"])
    title = (win.get("title") or win.get("app_id") or f"Окно #{wid}").strip()
    if len(title) > 52:
        title = title[:51] + "…"

    pinned, unpinned_auto = load_state()
    currently_sticky = (wid in pinned) or (is_pip_window(win) and wid not in unpinned_auto)

    if currently_sticky:
        pinned.discard(wid)
        if is_pip_window(win):
            unpinned_auto.add(wid)
        save_state(pinned, unpinned_auto)
        notify("Окно откреплено", title)
    else:
        if not win.get("is_floating"):
            niri_ipc({"Action": {"MoveWindowToFloating": {"id": wid}}})
        pinned.add(wid)
        unpinned_auto.discard(wid)
        save_state(pinned, unpinned_auto)
        notify("Закреплено на всех столах", title)
    return 0


def cmd_status() -> int:
    pinned, unpinned_auto = load_state()
    w_resp = niri_ipc("Windows")
    wins = (w_resp or {}).get("Ok", {}).get("Windows", []) if isinstance(w_resp, dict) else []
    active = []
    for w in wins:
        wid = int(w["id"])
        if wid in pinned or (is_pip_window(w) and wid not in unpinned_auto):
            active.append({
                "id": wid,
                "app_id": w.get("app_id"),
                "title": w.get("title"),
                "workspace_id": w.get("workspace_id"),
                "is_floating": w.get("is_floating"),
                "mode": "manual" if wid in pinned else "auto-pip",
            })
    print(json.dumps(active, ensure_ascii=False, indent=2))
    return 0


def run_daemon() -> int:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    lock_fd = open(LOCK_PATH, "w", encoding="utf-8")
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return 0

    def handle_stop(_sig, _frame):
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, handle_stop)
    signal.signal(signal.SIGINT, handle_stop)

    workspaces: dict[int, dict] = {}
    windows: dict[int, dict] = {}
    pinned, unpinned_auto = load_state()
    state_mtime = STATE_PATH.stat().st_mtime_ns if STATE_PATH.is_file() else 0

    def sync_state_from_disk() -> None:
        nonlocal pinned, unpinned_auto, state_mtime
        try:
            mt = STATE_PATH.stat().st_mtime_ns
        except OSError:
            return
        if mt != state_mtime:
            pinned, unpinned_auto = load_state()
            state_mtime = mt

    def write_state_back() -> None:
        nonlocal state_mtime
        save_state(pinned, unpinned_auto)
        try:
            state_mtime = STATE_PATH.stat().st_mtime_ns
        except OSError:
            pass

    def sticky_window_ids() -> list[int]:
        sync_state_from_disk()
        ids: list[int] = []
        for wid, w in windows.items():
            if not w.get("is_floating"):
                continue
            if wid in pinned or (is_pip_window(w) and wid not in unpinned_auto):
                ids.append(wid)
        return ids

    def pull_sticky_to_workspace(target_ws_id: int) -> None:
        target_ws = workspaces.get(target_ws_id)
        if not target_ws:
            return
        target_out = target_ws.get("output")
        for wid in sticky_window_ids():
            w = windows.get(wid)
            if not w:
                continue
            cur_ws_id = w.get("workspace_id")
            if cur_ws_id == target_ws_id:
                continue
            cur_ws = workspaces.get(cur_ws_id) if cur_ws_id is not None else None
            # На нескольких мониторах переносим окно только в пределах его монитора
            if target_out and cur_ws and cur_ws.get("output") and cur_ws["output"] != target_out:
                continue
            resp = niri_ipc({
                "Action": {
                    "MoveWindowToWorkspace": {
                        "window_id": wid,
                        "reference": {"Id": target_ws_id},
                        "focus": False,
                    }
                }
            })
            if isinstance(resp, dict) and "Ok" in resp:
                w["workspace_id"] = target_ws_id

    try:
        while True:
            sock_path = find_niri_socket()
            if not sock_path:
                time.sleep(1.0)
                continue
            try:
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                    s.connect(sock_path)
                    s.sendall(b'"EventStream"\n')
                    s.shutdown(socket.SHUT_WR)
                    with s.makefile("r", encoding="utf-8", errors="replace") as f:
                        for line in f:
                            line = line.strip()
                            if not line:
                                continue
                            try:
                                ev = json.loads(line)
                            except json.JSONDecodeError:
                                continue
                            if not isinstance(ev, dict):
                                continue

                            if "WorkspacesChanged" in ev:
                                ws_list = ev["WorkspacesChanged"].get("workspaces") or []
                                workspaces = {int(ws["id"]): ws for ws in ws_list if "id" in ws}
                                for ws in ws_list:
                                    if ws.get("is_active") and ws.get("is_focused"):
                                        pull_sticky_to_workspace(int(ws["id"]))

                            elif "WorkspaceActivated" in ev:
                                ws_id = int(ev["WorkspaceActivated"]["id"])
                                if ws_id in workspaces:
                                    out = workspaces[ws_id].get("output")
                                    for wid_ws, ws in workspaces.items():
                                        if ws.get("output") == out:
                                            ws["is_active"] = (wid_ws == ws_id)
                                pull_sticky_to_workspace(ws_id)

                            elif "WindowsChanged" in ev:
                                w_list = ev["WindowsChanged"].get("windows") or []
                                windows = {int(w["id"]): w for w in w_list if "id" in w}
                                sync_state_from_disk()
                                alive = set(windows.keys())
                                changed = False
                                for stale in list(pinned - alive):
                                    pinned.discard(stale)
                                    changed = True
                                for stale in list(unpinned_auto - alive):
                                    unpinned_auto.discard(stale)
                                    changed = True
                                if changed:
                                    write_state_back()

                            elif "WindowOpenedOrChanged" in ev:
                                w = ev["WindowOpenedOrChanged"].get("window")
                                if isinstance(w, dict) and "id" in w:
                                    wid = int(w["id"])
                                    prev = windows.get(wid)
                                    windows[wid] = w
                                    # Если закреплённое плавающее окно вернули в тайлинг — снимаем закрепление
                                    if prev and prev.get("is_floating") and not w.get("is_floating"):
                                        sync_state_from_disk()
                                        if wid in pinned:
                                            pinned.discard(wid)
                                            write_state_back()

                            elif "WindowClosed" in ev:
                                wid = int(ev["WindowClosed"]["id"])
                                windows.pop(wid, None)
                                sync_state_from_disk()
                                if wid in pinned or wid in unpinned_auto:
                                    pinned.discard(wid)
                                    unpinned_auto.discard(wid)
                                    write_state_back()
            except Exception:
                pass
            time.sleep(0.5)
    finally:
        try:
            lock_fd.close()
        except OSError:
            pass
    return 0


def main() -> int:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "daemon"
    if cmd == "daemon":
        return run_daemon()
    if cmd == "toggle":
        return cmd_toggle()
    if cmd == "status":
        return cmd_status()
    print("Использование: sticky-windows.py daemon|toggle|status", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
