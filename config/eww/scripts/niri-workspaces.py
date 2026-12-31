#!/usr/bin/env python3
"""
Потоковый слушатель воркспейсов Niri для eww deflisten.

Режимы:
  - без аргументов / once:
      плоский JSON-список [{"id":1,"idx":1,"active":false,"occupied":true,"urgent":false,"output":"eDP-1"}, ...]
  - grouped / grouped-once:
      группировка по экранам для всплывающих рабочих столов в панели:
      [
        {
          "output": "HDMI-A-1",
          "num": 1,
          "active_idx": 2,
          "focused": true,
          "urgent": false,
          "multi": true,
          "workspaces": [{"id":1,"idx":1,"active":false,"out_active":false,"occupied":true,"urgent":false}, ...]
        }, ...
      ]
"""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import time

SYS_STATE_PATH = Path.home() / ".config" / "theme-hub" / "system-state.json"


def _read_primary_output() -> str:
    try:
        if SYS_STATE_PATH.is_file():
            d = json.loads(SYS_STATE_PATH.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                return str(d.get("primary_output") or "").strip()
    except Exception:
        pass
    return ""


def _query_output_order() -> dict[str, tuple[int, int, str]]:
    """Возвращает ключ сортировки для каждого output: primary первый, далее по X, Y, имени."""
    primary = _read_primary_output()
    order: dict[str, tuple[int, int, str]] = {}
    try:
        r = subprocess.run(
            ["niri", "msg", "-j", "outputs"],
            capture_output=True,
            text=True,
            timeout=2.0,
        )
        if r.returncode == 0 and r.stdout.strip():
            data = json.loads(r.stdout)
            if isinstance(data, dict):
                for name, info in data.items():
                    if not isinstance(info, dict):
                        continue
                    log = info.get("logical") or {}
                    lx = int(log.get("x", 0)) if isinstance(log, dict) else 0
                    prio = 0 if (primary and name == primary) else 1
                    order[name] = (prio, lx, name)
    except Exception:
        pass
    return order


def build_flat(workspaces) -> list[dict]:
    out = []
    for ws in sorted(workspaces, key=lambda w: (w.get("output") or "", w.get("idx", 0))):
        out.append({
            "id": ws.get("id", 0),
            "idx": ws.get("idx", 0),
            "active": bool(ws.get("is_focused", False)),
            "out_active": bool(ws.get("is_active", False)),
            "occupied": ws.get("active_window_id") is not None,
            "urgent": bool(ws.get("is_urgent", False)),
            "output": ws.get("output") or "",
        })
    return out


def build_grouped(workspaces, output_order: dict[str, tuple[int, int, str]] | None = None) -> list[dict]:
    by_out: dict[str, list[dict]] = {}
    for ws in workspaces:
        out_name = str(ws.get("output") or "default")
        by_out.setdefault(out_name, []).append(ws)

    order = output_order if output_order is not None else _query_output_order()
    sorted_outs = sorted(by_out.keys(), key=lambda n: order.get(n, (2, 0, n)))
    multi = len(sorted_outs) > 1
    groups: list[dict] = []

    for num, out_name in enumerate(sorted_outs, start=1):
        ws_items = []
        active_idx = 1
        out_focused = False
        out_urgent = False
        for ws in sorted(by_out[out_name], key=lambda w: int(w.get("idx", 0))):
            is_focused = bool(ws.get("is_focused", False))
            is_active = bool(ws.get("is_active", False)) or is_focused
            is_urgent = bool(ws.get("is_urgent", False))
            idx = int(ws.get("idx", 0))
            if is_active:
                active_idx = idx
            if is_focused:
                out_focused = True
            if is_urgent:
                out_urgent = True
            ws_items.append({
                "id": ws.get("id", 0),
                "idx": idx,
                "active": is_focused,
                "out_active": is_active,
                "occupied": ws.get("active_window_id") is not None,
                "urgent": is_urgent,
            })
        groups.append({
            "output": out_name,
            "num": num,
            "active_idx": active_idx,
            "focused": out_focused,
            "urgent": out_urgent,
            "multi": multi,
            "workspaces": ws_items,
        })
    return groups


def emit(workspaces, grouped: bool = False, output_order: dict | None = None):
    payload = build_grouped(workspaces, output_order) if grouped else build_flat(workspaces)
    print(json.dumps(payload, separators=(",", ":")), flush=True)


def run_once(grouped: bool = False):
    proc = subprocess.Popen(
        ["niri", "msg", "-j", "event-stream"],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        bufsize=1,
    )
    workspaces: dict[int, dict] = {}
    out_order = _query_output_order() if grouped else {}
    last_outputs: frozenset[str] = frozenset()
    last_sys_mtime = -1
    try:
        assert proc.stdout is not None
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
                if grouped:
                    cur_outputs = frozenset(str(w.get("output") or "") for w in workspaces.values())
                    try:
                        cur_mtime = SYS_STATE_PATH.stat().st_mtime_ns if SYS_STATE_PATH.is_file() else 0
                    except OSError:
                        cur_mtime = 0
                    if not out_order or cur_outputs != last_outputs or cur_mtime != last_sys_mtime:
                        out_order = _query_output_order()
                        last_outputs = cur_outputs
                        last_sys_mtime = cur_mtime
                emit(workspaces.values(), grouped=grouped, output_order=out_order)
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
                    emit(workspaces.values(), grouped=grouped, output_order=out_order)
            elif "WorkspaceActiveWindowChanged" in ev:
                info = ev["WorkspaceActiveWindowChanged"]
                wid = info.get("workspace_id")
                if wid in workspaces:
                    workspaces[wid]["active_window_id"] = info.get("active_window_id")
                    emit(workspaces.values(), grouped=grouped, output_order=out_order)
            elif "WorkspaceUrgencyChanged" in ev:
                info = ev["WorkspaceUrgencyChanged"]
                wid = info.get("id")
                if wid in workspaces:
                    workspaces[wid]["is_urgent"] = bool(info.get("urgent", False))
                    emit(workspaces.values(), grouped=grouped, output_order=out_order)
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=2)
        except subprocess.SubprocessError:
            proc.kill()


def main():
    arg = sys.argv[1] if len(sys.argv) > 1 else ""
    grouped = arg in ("grouped", "grouped-once")
    if arg in ("once", "grouped-once"):
        try:
            raw = subprocess.run(
                ["niri", "msg", "-j", "workspaces"],
                capture_output=True, text=True, timeout=3,
            ).stdout
            ws_list = json.loads(raw) if raw.strip() else []
            emit(ws_list, grouped=grouped)
        except (OSError, ValueError, subprocess.SubprocessError):
            print("[]", flush=True)
        return

    while True:
        try:
            run_once(grouped=grouped)
        except Exception:
            pass
        time.sleep(2)


if __name__ == "__main__":
    main()
