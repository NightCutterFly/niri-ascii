#!/usr/bin/env python3
"""
Фокусирует окно-источник уведомления в Niri при клике по уведомлению в SwayNC.
Читает SWAYNC_DESKTOP_ENTRY и SWAYNC_APP_NAME из окружения.
"""
import glob
import json
import os
import subprocess
import sys
import time


ALIASES = {
    "telegram": ("org.telegram.desktop", "telegram"),
    "telegram desktop": ("org.telegram.desktop", "telegram"),
    "discord": ("vesktop", "discord"),
    "vesktop": ("vesktop", "discord"),
    "firefox": ("firefox", "mozilla"),
    "mozilla firefox": ("firefox", "mozilla"),
    "qbittorrent": ("org.qbittorrent.qbittorrent", "qbittorrent"),
    "steam": ("steam",),
    "spotify": ("spotify",),
    "obsidian": ("obsidian",),
    "kitty": ("kitty",),
    "dolphin": ("org.kde.dolphin", "dolphin"),
}


def ensure_niri_socket():
    if os.environ.get("NIRI_SOCKET"):
        return
    runtime = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    socks = sorted(
        glob.glob(os.path.join(runtime, "niri*.sock")),
        key=lambda p: os.path.getmtime(p) if os.path.exists(p) else 0,
        reverse=True,
    )
    if socks:
        os.environ["NIRI_SOCKET"] = socks[0]


def run_json(args):
    ensure_niri_socket()
    try:
        out = subprocess.run(args, capture_output=True, text=True, timeout=2).stdout
        return json.loads(out) if out.strip() else []
    except (OSError, ValueError, subprocess.SubprocessError):
        return []


def score_window(win, tokens):
    app_id = (win.get("app_id") or "").lower()
    title = (win.get("title") or "").lower()
    score = 0
    for t in tokens:
        if not t:
            continue
        if app_id == t:
            score = max(score, 100)
        elif app_id.endswith("." + t) or t in app_id:
            score = max(score, 70)
        elif t in title:
            score = max(score, 40)
    if score > 0 and win.get("is_urgent"):
        score += 20
    return score


def main():
    desktop = (os.environ.get("SWAYNC_DESKTOP_ENTRY") or "").strip().lower()
    if desktop.endswith(".desktop"):
        desktop = desktop[:-8]
    app_name = (os.environ.get("SWAYNC_APP_NAME") or "").strip().lower()

    if len(sys.argv) >= 2 and not desktop and not app_name:
        app_name = sys.argv[1].strip().lower()

    tokens = []
    for raw in (desktop, app_name):
        if raw and raw not in tokens:
            tokens.append(raw)
        if raw in ALIASES:
            for a in ALIASES[raw]:
                if a not in tokens:
                    tokens.append(a)
        # Если app_name из нескольких слов (например "Telegram Desktop"), добавим первое слово
        first = raw.split()[0] if raw else ""
        if len(first) >= 3 and first not in tokens:
            tokens.append(first)

    best = None
    for attempt in range(2):
        windows = run_json(["niri", "msg", "-j", "windows"])
        best_score = 0
        for w in windows:
            sc = score_window(w, tokens)
            if sc > best_score:
                best_score = sc
                best = w
        if best and best_score > 0:
            break
        if attempt == 0:
            time.sleep(0.25)

    if best and "id" in best:
        ensure_niri_socket()
        subprocess.run(
            ["niri", "msg", "action", "focus-window", "--id", str(best["id"])],
            capture_output=True,
            timeout=2,
        )


if __name__ == "__main__":
    main()
