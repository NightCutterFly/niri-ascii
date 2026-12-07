#!/usr/bin/env -S python3 -S -E
"""
Медиаплеер через MPRIS (D-Bus), без playerctl.

    mpris.py            — "исполнитель — трек|Playing|"
    mpris.py title      — только название трека
    mpris.py status     — только статус (Playing/Paused/Stopped)
    mpris.py player     — имя MPRIS-игрока
    mpris.py play|pause|resume|next|prev|stop

Почему Python, а не shell: значение в GVariant экранируется — у трека
"Don't cry over split milk" апостроф приходит как \' , и обычный grep
по [^']* обрывается на нём (в виджете было пусто или «Don»).
Здесь разбор делается по правилам GVariant.
"""
import os
import re
import subprocess
import sys

BUS = "org.freedesktop.DBus"
MPRIS_IFACE = "org.mpris.MediaPlayer2"
PLAYER_IFACE = "org.mpris.MediaPlayer2.Player"
PLAYER_PATH = "/org/mpris/MediaPlayer2"
CACHE = os.path.expanduser("~/.cache/eww/mpris-player")

# Строка GVariant. Значение заключено либо в одинарные кавычки, либо
# в двойные — GVariant переключает стиль, если внутри есть одинарная
# кавычка: <"Don't Cry Over Spilt Milk">. Поэтому разбираем оба вида,
# причём набор запрещённых символов внутри зависит от вида кавычек.
STR_RE = {
    "'": r"'([^'\\]*(?:\\.[^'\\]*)*)'",
    '"': r'"([^"\\]*(?:\\.[^"\\]*)*)"',
}


def unescape(value):
    """Раскрыть экранирование GVariant: \\' -> ', \\\" -> \", \\\\ -> \\."""
    out = []
    i = 0
    while i < len(value):
        c = value[i]
        if c == "\\" and i + 1 < len(value):
            nxt = value[i + 1]
            if nxt in "'\"\\":
                out.append(nxt)
                i += 2
                continue
            if nxt == "n":
                out.append("\n")
                i += 2
                continue
            if nxt == "t":
                out.append("\t")
                i += 2
                continue
        out.append(c)
        i += 1
    return "".join(out)


def field(meta, name, in_list=False):
    """Достать строковое поле из метаданных MPRIS.

    Пробуем оба вида кавычек: внутри значения может быть апостроф,
    и тогда GVariant выбирает двойные кавычки.
    """
    prefix = r"'" + re.escape(name) + r"': <"
    if in_list:
        prefix += r"\["
    for quote, pattern in STR_RE.items():
        m = re.search(prefix + pattern + (r"\]" if in_list else "") + r">", meta)
        if m:
            return unescape(m.group(1))
    return ""


def run(args, timeout=3):
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        return r.stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def gdbus(dest, path, method, *args):
    return run(["gdbus", "call", "--session", "--dest", dest,
                "--object-path", path, "--method", method, *args])


def list_players():
    """Все активные MPRIS-плееры на сессионной шине."""
    names = run(["gdbus", "call", "--session", "--dest", BUS,
                 "--object-path", "/org/freedesktop/DBus",
                 "--method", "org.freedesktop.DBus.ListNames"])
    return re.findall(r"org\.mpris\.MediaPlayer2\.[A-Za-z0-9._-]+", names)


def save_cache(name):
    try:
        os.makedirs(os.path.dirname(CACHE), exist_ok=True)
        with open(CACHE, "w") as f:
            f.write(name)
    except OSError:
        pass


def find_player():
    """MPRIS-плеер: приоритет у играющего (Playing), затем кэш, затем первый в списке."""
    players = list_players()
    if not players:
        return ""

    cached = ""
    try:
        with open(CACHE) as f:
            cached = f.read().strip()
    except OSError:
        pass

    # Если кэшированный плеер сейчас играет — сразу возвращаем его.
    if cached in players and get_status(cached) == "Playing":
        return cached

    # Иначе ищем любой играющий плеер.
    for p in players:
        if p != cached and get_status(p) == "Playing":
            save_cache(p)
            return p

    # Никто не играет: остаёмся на кэшированном, если он жив, иначе берём первый.
    chosen = cached if cached in players else players[0]
    if chosen != cached:
        save_cache(chosen)
    return chosen


def prop(player, name):
    out = gdbus(player, PLAYER_PATH, "org.freedesktop.DBus.Properties.Get",
                PLAYER_IFACE, name)
    return out


def get_display(player):
    """За один запрос Metadata получить 'Исполнитель — Трек'."""
    meta = prop(player, "Metadata")
    title = field(meta, "xesam:title")
    artist = field(meta, "xesam:artist", in_list=True) or field(meta, "xesam:artist")
    if title and artist and artist != title:
        return f"{artist} — {title}"
    return title or "—"


def get_title(player):
    return field(prop(player, "Metadata"), "xesam:title")


def get_artist(player):
    meta = prop(player, "Metadata")
    artist = field(meta, "xesam:artist", in_list=True)
    if not artist:
        artist = field(meta, "xesam:artist")
    return artist


def get_status(player):
    out = prop(player, "PlaybackStatus")
    m = re.search(r"'([A-Za-z]+)'", out)
    return m.group(1) if m else ""


def act(player, method):
    gdbus(player, PLAYER_PATH, f"{PLAYER_IFACE}.{method}")


def sync_eww(player):
    """Обновить media_label и media_status в eww одним вызовом."""
    if not player:
        label, status = "", ""
    else:
        label = get_display(player)
        status = get_status(player)
    run(["eww", "update", f"media_label={label}", f"media_status={status}"])


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "info"
    player = find_player()

    if mode == "sync":
        sync_eww(player)
        return

    if not player:
        if mode in ("title", "status", "player", "display"):
            print("")
        else:
            print("нет плеера||")
        return

    if mode == "display":
        print(get_display(player))
    elif mode == "player":
        print(player)
    elif mode == "title":
        print(get_title(player))
    elif mode == "status":
        print(get_status(player))
    elif mode in ("play", "pause", "resume", "next", "prev", "stop"):
        if mode == "play":
            act(player, "PlayPause")
        elif mode == "next" or mode == "prev":
            # MPRIS Next/Previous всегда продолжают воспроизведение.
            # Если трек был на паузе — гасим сразу, как только плеер
            # перейдёт в Playing (пауза сразу после Next приходит
            # раньше, чем Spotify применит переключение, и теряется).
            was = get_status(player)
            act(player, "Next" if mode == "next" else "Previous")
            if was != "Playing":
                for _ in range(15):
                    sleep(0.05)
                    if get_status(player) == "Playing":
                        act(player, "Pause")
                        break
        else:
            act(player, {"pause": "Pause", "resume": "Play",
                         "stop": "Stop"}[mode])
        sync_eww(player)
    else:
        line = get_display(player)
        status = get_status(player)
        print(f"{line}|{status}|")


if __name__ == "__main__":
    from time import sleep
    main()
