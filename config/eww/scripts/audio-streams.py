#!/usr/bin/env python3
"""
Единый контроллер источников звука для Eww: PipeWire (sink-inputs) + MPRIS.

Команды:
  audio-streams.py sync                  — обновить все переменные eww (bar + popup)
  audio-streams.py poll                  — обновить defvar в eww и напечатать media_label
  audio-streams.py toggle-popup          — обновить список и открыть/закрыть media-popup
  audio-streams.py select <key>          — закрепить источник для показа на панели
  audio-streams.py auto                  — вернуть автоматический выбор источника
  audio-streams.py mute <sid>            — переключить мут конкретного потока PipeWire
  audio-streams.py mute-current          — переключить мут выбранного на панели потока
  audio-streams.py vol <sid> <0..100>    — установить громкость потока PipeWire
  audio-streams.py action prev|play|next — управление выбранным MPRIS-плеером
  audio-streams.py dump                  — вывести JSON текущего состояния (для отладки)
"""
import json
import os
import re
import shlex
import subprocess
import sys
import threading
import time

EWW = shlex.split(os.environ.get("EWW_BIN", "eww"))
CACHE_DIR = os.path.expanduser("~/.cache/eww")
STATE_FILE = os.path.join(CACHE_DIR, "media-selected.json")
MPRIS_CACHE = os.path.join(CACHE_DIR, "mpris-player")
DRAG_TS_FILE = os.path.join(CACHE_DIR, "vol-drag.ts")

MPRIS_IFACE = "org.mpris.MediaPlayer2"
PLAYER_IFACE = "org.mpris.MediaPlayer2.Player"
PLAYER_PATH = "/org/mpris/MediaPlayer2"

GENERIC_MEDIA_NAMES = {
    "", "audiostream", "audio stream", "playback", "alsa plug-in",
    "output", "stream", "cubeb", "webrtc voiceengine", "audiocallbackdriver",
}


def run(args, timeout=3):
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        return r.stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def load_selection():
    try:
        with open(STATE_FILE) as f:
            data = json.load(f)
        if isinstance(data, dict) and data.get("mode") in ("auto", "manual"):
            return data
    except (OSError, ValueError, TypeError):
        pass
    return {"mode": "auto", "key": "", "bus": ""}


def save_selection(data):
    try:
        os.makedirs(CACHE_DIR, exist_ok=True)
        tmp = STATE_FILE + ".tmp"
        with open(tmp, "w") as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp, STATE_FILE)
    except OSError:
        pass


def save_mpris_cache(bus):
    if not bus:
        return
    try:
        os.makedirs(CACHE_DIR, exist_ok=True)
        with open(MPRIS_CACHE, "w") as f:
            f.write(bus)
    except OSError:
        pass


def get_sink_inputs():
    raw = run(["pactl", "--format=json", "list", "sink-inputs"])
    if not raw.strip():
        return []
    try:
        items = json.loads(raw)
    except ValueError:
        return []
    if not isinstance(items, list):
        return []

    streams = []
    for it in items:
        if not isinstance(it, dict):
            continue
        props = it.get("properties") or {}
        if props.get("media.role") == "event":
            continue
        sid = it.get("index")
        if sid is None:
            continue
        sid_str = str(sid)
        if not sid_str.isdigit():
            continue

        app = (
            props.get("application.name")
            or props.get("node.name")
            or props.get("application.process.binary")
            or f"Поток #{sid_str}"
        ).strip()
        binary = (props.get("application.process.binary") or "").strip().lower()
        media = (props.get("media.name") or "").strip()
        pid_raw = props.get("application.process.id") or ""
        pid = int(pid_raw) if str(pid_raw).isdigit() else 0

        # Вычисляем среднюю громкость в % по каналам
        vol_dict = it.get("volume") or {}
        pcts = []
        if isinstance(vol_dict, dict):
            for ch in vol_dict.values():
                if isinstance(ch, dict):
                    vp = str(ch.get("value_percent", ""))
                    m = re.search(r"(\d+)", vp)
                    if m:
                        pcts.append(int(m.group(1)))
        vol = round(sum(pcts) / len(pcts)) if pcts else 100
        vol = max(0, min(100, vol))

        streams.append({
            "sid": sid_str,
            "app": app,
            "binary": binary,
            "media": media,
            "pid": pid,
            "muted": bool(it.get("mute", False)),
            "corked": bool(it.get("corked", False)),
            "vol": vol,
        })
    return streams


def _busctl_json(args, timeout=2):
    raw = run(["busctl", "--user", "--json=short", *args], timeout=timeout)
    if not raw.strip():
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return None


def _busctl_props(bus, iface):
    res = _busctl_json(["call", bus, PLAYER_PATH, "org.freedesktop.DBus.Properties", "GetAll", "s", iface])
    if isinstance(res, dict):
        data = res.get("data")
        if isinstance(data, list) and data and isinstance(data[0], dict):
            return data[0]
    return {}


def _bv_str(props, key):
    item = props.get(key)
    if isinstance(item, dict):
        val = item.get("data")
        if isinstance(val, str):
            return val.strip()
        if isinstance(val, list):
            for x in val:
                if isinstance(x, str) and x.strip():
                    return x.strip()
    return ""


def _inspect_player(bus, pid=0):
    res = {}

    def _fetch(slot, iface):
        res[slot] = _busctl_props(bus, iface)

    t1 = threading.Thread(target=_fetch, args=("p", PLAYER_IFACE))
    t2 = threading.Thread(target=_fetch, args=("r", MPRIS_IFACE))
    t1.start()
    t2.start()
    t1.join()
    t2.join()

    p_props = res.get("p") or {}
    if not p_props:
        return None
    r_props = res.get("r") or {}

    status = _bv_str(p_props, "PlaybackStatus")
    meta_wrap = p_props.get("Metadata")
    meta = meta_wrap.get("data") if isinstance(meta_wrap, dict) and isinstance(meta_wrap.get("data"), dict) else {}
    title = _bv_str(meta, "xesam:title")
    artist = _bv_str(meta, "xesam:artist")
    identity = _bv_str(r_props, "Identity")
    desktop = _bv_str(r_props, "DesktopEntry").lower()

    short = bus.removeprefix("org.mpris.MediaPlayer2.").split(".")[0].lower()
    if title and artist and artist.lower() != title.lower():
        display = f"{artist} — {title}"
    else:
        display = title or identity or short.capitalize()

    return {
        "bus": bus,
        "short": short,
        "identity": identity or short.capitalize(),
        "desktop": desktop,
        "pid": int(pid) if pid else 0,
        "status": status,
        "title": title,
        "artist": artist,
        "display": display,
    }


def get_mpris_players():
    items = _busctl_json(["list"])
    targets = []
    if isinstance(items, list):
        for it in items:
            if not isinstance(it, dict):
                continue
            name = it.get("name") or ""
            if name.startswith("org.mpris.MediaPlayer2."):
                targets.append((name, it.get("pid") or 0))
    if not targets:
        return []
    if len(targets) == 1:
        p = _inspect_player(targets[0][0], targets[0][1])
        return [p] if p else []

    out = [None] * len(targets)

    def _worker(idx, bus, pid):
        out[idx] = _inspect_player(bus, pid)

    threads = [threading.Thread(target=_worker, args=(i, b, pid)) for i, (b, pid) in enumerate(targets)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return [p for p in out if p]


def match_mpris_to_stream(stream, players):
    # 1. Точное совпадение по PID
    if stream["pid"] > 0:
        for p in players:
            if p["pid"] == stream["pid"]:
                return p
    # 2. Совпадение по имени бинарника / desktop / identity / short
    app_l = stream["app"].lower()
    bin_l = stream["binary"].lower()
    tokens = {t for t in (app_l, bin_l) if t}
    for p in players:
        p_tokens = {t for t in (p["short"], p["desktop"], p["identity"].lower()) if t}
        if tokens & p_tokens:
            return p
        for t in tokens:
            for pt in p_tokens:
                if len(t) >= 3 and len(pt) >= 3 and (t in pt or pt in t):
                    return p
    return None


def clean_stream_title(app, media, sid=""):
    ml = (media or "").strip().lower()
    if ml == "audiocallbackdriver":
        return f"WebAudio #{sid}" if sid else app
    if not ml or ml in GENERIC_MEDIA_NAMES:
        return app
    return media


def build_sources():
    box = {}

    def _s():
        box["streams"] = get_sink_inputs()

    def _p():
        box["players"] = get_mpris_players()

    t1 = threading.Thread(target=_s)
    t2 = threading.Thread(target=_p)
    t1.start()
    t2.start()
    t1.join()
    t2.join()
    streams = box.get("streams") or []
    players = box.get("players") or []

    # Группируем потоки по совпавшему MPRIS-плееру
    by_bus = {}
    stream_to_player = {}
    for s in streams:
        p = match_mpris_to_stream(s, players)
        if p:
            stream_to_player[s["sid"]] = p
            by_bus.setdefault(p["bus"], []).append(s)

    sources = []

    # 1. Все PipeWire sink-inputs (включая склеенные с MPRIS)
    for s in streams:
        p = stream_to_player.get(s["sid"])
        if p:
            siblings = by_bus.get(p["bus"], [])
            # Если один поток у плеера — смело берём красивый artist — title из MPRIS.
            # Если несколько вкладок (как в Firefox) — MPRIS-заголовок даём той вкладке,
            # чьё media.name содержит xesam:title, а остальным оставляем их media.name.
            use_mpris_meta = False
            if len(siblings) == 1:
                use_mpris_meta = True
            elif p["title"] and p["title"].lower() in s["media"].lower():
                use_mpris_meta = True

            if use_mpris_meta and p["display"]:
                title = p["display"]
                status = p["status"]
                playing = (status == "Playing") and not s["muted"]
            else:
                title = clean_stream_title(s["app"], s["media"], s["sid"])
                status = "Playing" if (not s["corked"] and not s["muted"]) else "Paused"
                playing = (not s["corked"]) and (not s["muted"])

            sources.append({
                "key": f"stream:{s['sid']}",
                "sid": s["sid"],
                "bus": p["bus"],
                "app": s["app"],
                "title": title,
                "bar_label": title,
                "muted": s["muted"],
                "corked": s["corked"],
                "vol": s["vol"],
                "status": status,
                "playing": playing,
                "has_sid": True,
                "has_mpris": True,
            })
        else:
            title = clean_stream_title(s["app"], s["media"], s["sid"])
            bar_label = title if title != s["app"] else s["app"]
            playing = (not s["corked"]) and (not s["muted"])
            sources.append({
                "key": f"stream:{s['sid']}",
                "sid": s["sid"],
                "bus": "",
                "app": s["app"],
                "title": title,
                "bar_label": bar_label,
                "muted": s["muted"],
                "corked": s["corked"],
                "vol": s["vol"],
                "status": "Playing" if playing else "Paused",
                "playing": playing,
                "has_sid": True,
                "has_mpris": False,
            })

    # 2. MPRIS-плееры без активного sink-input (например, на паузе)
    for p in players:
        if p["bus"] in by_bus:
            continue
        playing = (p["status"] == "Playing")
        sources.append({
            "key": f"mpris:{p['bus']}",
            "sid": "",
            "bus": p["bus"],
            "app": p["identity"],
            "title": p["display"],
            "bar_label": p["display"],
            "muted": False,
            "corked": not playing,
            "vol": 100,
            "status": p["status"],
            "playing": playing,
            "has_sid": False,
            "has_mpris": True,
        })

    # Сортируем: играющие выше, затем с потоком PipeWire, затем по имени приложения
    sources.sort(key=lambda x: (
        0 if (x["playing"] and not x["muted"]) else 1,
        0 if x["has_mpris"] else 1,
        0 if x["has_sid"] else 1,
        x["app"].lower(),
        int(x["sid"]) if x["sid"].isdigit() else 0,
    ))
    return sources


def pick_active(sources, sel):
    if not sources:
        return None, sel

    mode = sel.get("mode", "auto")
    if mode == "manual":
        want_key = sel.get("key", "")
        for s in sources:
            if s["key"] == want_key:
                return s, sel
        # Если поток пересоздался, пробуем найти по тому же MPRIS bus
        want_bus = sel.get("bus", "")
        if want_bus:
            matches = [s for s in sources if s["bus"] == want_bus]
            if len(matches) == 1:
                new_sel = {"mode": "manual", "key": matches[0]["key"], "bus": want_bus}
                save_selection(new_sel)
                return matches[0], new_sel
        # Выбранный источник закрылся — возвращаемся в авто-режим
        sel = {"mode": "auto", "key": "", "bus": ""}
        save_selection(sel)

    # Авто-режим: приоритет играющим и не замученным
    for pred in (
        lambda x: x["has_mpris"] and x["status"] == "Playing" and not x["muted"],
        lambda x: x["has_sid"] and not x["corked"] and not x["muted"],
        lambda x: x["has_mpris"] and x["status"] == "Playing",
        lambda x: x["has_mpris"],
        lambda x: True,
    ):
        for s in sources:
            if pred(s):
                return s, sel
    return sources[0], sel


def build_state(sources=None):
    if sources is None:
        sources = build_sources()
    sel = load_selection()
    active, sel = pick_active(sources, sel)

    active_key = active["key"] if active else ""
    if active and active["bus"]:
        save_mpris_cache(active["bus"])

    ui_items = []
    for s in sources:
        if s["muted"]:
            state_sym = "✕"
        elif s["playing"]:
            state_sym = "▶"
        else:
            state_sym = "⏸"
        ui_items.append({
            "key": s["key"],
            "sid": s["sid"],
            "app": s["app"],
            "title": s["title"],
            "muted": s["muted"],
            "vol": s["vol"],
            "selected": (s["key"] == active_key),
            "playing": s["playing"],
            "has_sid": s["has_sid"],
            "has_mpris": s["has_mpris"],
            "state": state_sym,
        })

    return {
        "label": active["bar_label"] if active else "",
        "status": active["status"] if active else "",
        "muted": "true" if (active and active["muted"]) else "false",
        "has_sid": "true" if (active and active["has_sid"]) else "false",
        "active_sid": active["sid"] if (active and active["has_sid"]) else "",
        "active_vol": str(active["vol"]) if (active and active["has_sid"]) else "0",
        "active_app": active["app"] if active else "",
        "count": str(len(sources)),
        "mode": sel.get("mode", "auto"),
        "active": active,
        "streams": ui_items,
    }


def is_dragging_volume():
    try:
        with open(DRAG_TS_FILE) as f:
            ts = int(f.read().strip())
        return (int(time.time() * 1000) - ts) < 600
    except (OSError, ValueError):
        return False


def push_eww(st, include_label=True, force_vol=False):
    try:
        pflag = os.path.expanduser("~/.cache/eww/media.playing")
        os.makedirs(os.path.dirname(pflag), exist_ok=True)
        is_playing = "1" if (st["status"] == "Playing" and st["muted"] != "true") else "0"
        with open(pflag, "w", encoding="utf-8") as _f:
            _f.write(is_playing + "\n")
    except OSError:
        pass
    payload = json.dumps(st["streams"], ensure_ascii=False, separators=(",", ":"))
    args = EWW + [
        "update",
        f"media_status={st['status']}",
        f"media_muted={st['muted']}",
        f"media_active_sid={st['active_sid']}",
        f"media_active_app={st['active_app']}",
        f"media_count={st['count']}",
        f"media_mode={st['mode']}",
        f"media_streams={payload}",
    ]
    if force_vol or not is_dragging_volume():
        args.append(f"media_active_vol={st['active_vol']}")
    if include_label:
        args.append(f"media_label={st['label']}")
    run(args, timeout=5)


def _mpris_status(bus):
    res = _busctl_json(["get-property", bus, PLAYER_PATH, PLAYER_IFACE, "PlaybackStatus"], timeout=2)
    if isinstance(res, dict) and isinstance(res.get("data"), str):
        return res["data"]
    return ""


def mpris_act(bus, action):
    if action == "play":
        run(["busctl", "--user", "call", bus, PLAYER_PATH, PLAYER_IFACE, "PlayPause"], timeout=2)
    elif action in ("next", "prev"):
        was = _mpris_status(bus)
        run(["busctl", "--user", "call", bus, PLAYER_PATH, PLAYER_IFACE, "Next" if action == "next" else "Previous"], timeout=2)
        if was != "Playing":
            for _ in range(12):
                time.sleep(0.05)
                if _mpris_status(bus) == "Playing":
                    run(["busctl", "--user", "call", bus, PLAYER_PATH, PLAYER_IFACE, "Pause"], timeout=2)
                    break


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "sync"

    if cmd == "dump":
        st = build_state()
        print(json.dumps(st, ensure_ascii=False, indent=2))
        return

    if cmd == "poll":
        st = build_state()
        push_eww(st, include_label=False)
        print(st["label"])
        return

    if cmd == "sync":
        st = build_state()
        push_eww(st, include_label=True)
        return

    if cmd == "toggle-popup":
        st = build_state()
        push_eww(st, include_label=True)
        run(EWW + ["open", "--toggle", "media-popup"], timeout=3)
        return

    if cmd == "auto":
        save_selection({"mode": "auto", "key": "", "bus": ""})
        st = build_state()
        push_eww(st, include_label=True, force_vol=True)
        return

    if cmd == "select" and len(sys.argv) >= 3:
        key = sys.argv[2]
        if not re.match(r"^(stream:\d+|mpris:org\.mpris\.MediaPlayer2\.[A-Za-z0-9._-]+)$", key):
            sys.exit(1)
        sources = build_sources()
        bus = ""
        for s in sources:
            if s["key"] == key:
                bus = s["bus"]
                break
        save_selection({"mode": "manual", "key": key, "bus": bus})
        st = build_state(sources)
        push_eww(st, include_label=True, force_vol=True)
        return

    if cmd == "mute" and len(sys.argv) >= 3:
        sid = sys.argv[2]
        if not sid.isdigit():
            sys.exit(1)
        run(["pactl", "set-sink-input-mute", sid, "toggle"])
        st = build_state()
        push_eww(st, include_label=True)
        return

    if cmd == "mute-current":
        st = build_state()
        active = st["active"]
        if active and active["sid"].isdigit():
            run(["pactl", "set-sink-input-mute", active["sid"], "toggle"])
            st = build_state()
            push_eww(st, include_label=True)
        return

    if cmd == "vol" and len(sys.argv) >= 4:
        sid = sys.argv[2]
        raw_v = sys.argv[3]
        if not sid.isdigit():
            sys.exit(1)
        try:
            v = int(round(float(raw_v)))
        except ValueError:
            sys.exit(1)
        v = max(0, min(100, v))
        run(["pactl", "set-sink-input-volume", sid, f"{v}%"])
        # Мгновенно обновляем процент в уже открытом списке (без тяжёлого опроса D-Bus)
        cur_raw = run(EWW + ["get", "media_streams"], timeout=2).strip()
        try:
            items = json.loads(cur_raw) if cur_raw else None
        except ValueError:
            items = None
        if isinstance(items, list):
            changed = False
            upd = [f"media_active_vol={v}"]
            for it in items:
                if isinstance(it, dict) and str(it.get("sid", "")) == sid:
                    it["vol"] = v
                    changed = True
            if changed:
                payload = json.dumps(items, ensure_ascii=False, separators=(",", ":"))
                upd.append(f"media_streams={payload}")
            run(EWW + ["update", *upd], timeout=2)
            return
        st = build_state()
        push_eww(st, include_label=False)
        return

    if cmd == "action" and len(sys.argv) >= 3:
        action = sys.argv[2]
        if action not in ("prev", "play", "next"):
            sys.exit(1)
        st = build_state()
        active = st["active"]
        bus = active["bus"] if active else ""
        if not bus:
            # Если выбран поток без MPRIS — берём первый доступный MPRIS
            players = get_mpris_players()
            bus = players[0]["bus"] if players else ""
        if bus:
            mpris_act(bus, action)
            time.sleep(0.08)
        st = build_state()
        push_eww(st, include_label=True)
        return

    print(__doc__, file=sys.stderr)
    sys.exit(1)


if __name__ == "__main__":
    main()
