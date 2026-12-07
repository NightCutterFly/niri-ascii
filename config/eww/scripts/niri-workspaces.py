#!/usr/bin/env python3
"""
Потоковый слушатель воркспейсов Niri для eww deflisten.
Выводит по одной JSON-строке при каждом изменении воркспейсов:
  [{"id":1,"idx":1,"active":false,"occupied":true,"urgent":false}, ...]
"""
import json
import subprocess
import sys
import time


def emit(workspaces):
    out = []
    for ws in sorted(workspaces, key=lambda w: (w.get("output") or "", w.get("idx", 0))):
        out.append({
            "id": ws.get("id", 0),
            "idx": ws.get("idx", 0),
            "active": bool(ws.get("is_focused", False)),
            "occupied": ws.get("active_window_id") is not None,
            "urgent": bool(ws.get("is_urgent", False)),
        })
    print(json.dumps(out, separators=(",", ":")), flush=True)


def run_once():
    proc = subprocess.Popen(
        ["niri", "msg", "-j", "event-stream"],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        bufsize=1,
    )
    workspaces = {}
    try:
        for line in proc.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if not isinstance(ev, dict):
                continue

            if "WorkspacesChanged" in ev:
                ws_list = ev["WorkspacesChanged"].get("workspaces") or []
                workspaces = {w["id"]: w for w in ws_list if "id" in w}
                emit(workspaces.values())
            elif "WorkspaceActivated" in ev:
                info = ev["WorkspaceActivated"]
                aid = info.get("id")
                focused = info.get("focused", False)
                target_out = workspaces.get(aid, {}).get("output")
                for wid, w in workspaces.items():
                    if w.get("output") == target_out:
                        w["is_active"] = (wid == aid)
                    if focused:
                        w["is_focused"] = (wid == aid)
                if workspaces:
                    emit(workspaces.values())
            elif "WorkspaceActiveWindowChanged" in ev:
                info = ev["WorkspaceActiveWindowChanged"]
                wid = info.get("workspace_id")
                if wid in workspaces:
                    workspaces[wid]["active_window_id"] = info.get("active_window_id")
                    emit(workspaces.values())
            elif "WorkspaceUrgencyChanged" in ev:
                info = ev["WorkspaceUrgencyChanged"]
                wid = info.get("id")
                if wid in workspaces:
                    workspaces[wid]["is_urgent"] = bool(info.get("urgent", False))
                    emit(workspaces.values())
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=2)
        except subprocess.SubprocessError:
            proc.kill()


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "once":
        try:
            raw = subprocess.run(
                ["niri", "msg", "-j", "workspaces"],
                capture_output=True, text=True, timeout=3,
            ).stdout
            ws_list = json.loads(raw) if raw.strip() else []
            emit(ws_list)
        except (OSError, ValueError, subprocess.SubprocessError):
            print("[]", flush=True)
        return

    while True:
        try:
            run_once()
        except Exception:
            pass
        time.sleep(2)


if __name__ == "__main__":
    main()
