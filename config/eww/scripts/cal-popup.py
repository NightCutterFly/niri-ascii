#!/usr/bin/env python3
"""
Календарь для eww.

Состояние (показываемый год/месяц) лежит в ~/.cache/eww/cal-state.json,
поэтому скрипту не нужно спрашивать eww обратно — это убирает лишние
круговые IPC-запросы. В eww сетка уходит ОДНИМ вызовом `eww update`.

Команды:
  cal-popup.py nav prev|next|prev-year|next-year|today|up|down
        сдвиг месяца/года; up = назад, down = вперёд (прокрутка колесом)
  cal-popup.py refresh
        пересчитать сетку. Если окно календаря сейчас закрыто —
        вернуть текущий месяц (чтобы при открытии всегда был свежий месяц)
  cal-popup.py month
        напечатать "ГГГГ-ММ" — для диагностики
"""
import datetime
import json
import os
import shlex
import subprocess
import sys

# EWW_BIN позволяет указать другой бинарь/конфиг, например
# EWW_BIN="eww -c ~/.config/eww-test". По умолчанию — обычный eww.
EWW = shlex.split(os.environ.get("EWW_BIN", "eww"))
STATE = os.environ.get(
    "CAL_STATE", os.path.expanduser("~/.cache/eww/cal-state.json")
)

MONTHS = [
    "Январь", "Февраль", "Март", "Апрель", "Май", "Июнь",
    "Июль", "Август", "Сентябрь", "Октябрь", "Ноябрь", "Декабрь",
]


def load_state():
    try:
        with open(STATE) as f:
            data = json.load(f)
        y = int(data.get("y", 0))
        m = int(data.get("m", 0))
        if 1 <= m <= 12 and 1 <= y <= 9999:
            return y, m
    except (OSError, ValueError, TypeError):
        pass
    today = datetime.date.today()
    return today.year, today.month


def save_state(y, m):
    try:
        os.makedirs(os.path.dirname(STATE), exist_ok=True)
        tmp = STATE + ".tmp"
        with open(tmp, "w") as f:
            json.dump({"y": y, "m": m}, f)
        os.replace(tmp, STATE)
    except OSError:
        pass


def eww_get(name):
    try:
        out = subprocess.run(
            EWW + ["get", name], capture_output=True, text=True, timeout=3
        ).stdout.strip()
        return out
    except (OSError, subprocess.SubprocessError):
        return ""


def build(year, month):
    """Заголовок и сетка 6x7. Классы: cal-day [other|weekend|today].

    Сетка всегда 6 строк: первые дни могут относиться к прошлому месяцу,
    последние — к следующему, чтобы высота окна не прыгала.
    """
    today = datetime.date.today()
    first = datetime.date(year, month, 1)
    # datetime.weekday(): пн=0 … вс=6
    start = first - datetime.timedelta(days=first.weekday())

    cells = []
    for i in range(42):
        d = start + datetime.timedelta(days=i)
        cls = ["cal-day"]
        if d.month != month:
            cls.append("other")
        if d.weekday() >= 5:
            cls.append("weekend")
        if d == today:
            cls.append("today")
        cells.append({"d": str(d.day), "c": " ".join(cls)})

    weeks = [cells[i:i + 7] for i in range(0, 42, 7)]
    return f"{MONTHS[month - 1]} {year}", weeks


def eww_update(title, grid):
    """Один вызов eww: заголовок и сетка сразу."""
    try:
        subprocess.run(
            EWW + ["update", f"cal_title={title}", f"cal_grid={grid}"],
            timeout=5, capture_output=True,
        )
    except (OSError, subprocess.SubprocessError):
        pass


def calendar_is_open():
    try:
        out = subprocess.run(
            EWW + ["active-windows"], capture_output=True, text=True, timeout=3
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    return any(line.split(":")[0].strip() == "calendar" for line in out.splitlines())


def shift(year, month, delta_months):
    idx = year * 12 + (month - 1) + delta_months
    return idx // 12, idx % 12 + 1


def main():
    if len(sys.argv) < 2:
        print(__doc__, file=sys.stderr)
        sys.exit(1)
    cmd = sys.argv[1]
    today = datetime.date.today()
    y, m = load_state()

    if cmd == "month":
        print(f"{y:04d}-{m:02d}")
        return

    if cmd == "refresh":
        # Календарь закрыт — держим текущий месяц, чтобы открытие
        # всегда показывало «сегодняшний» месяц.
        if not calendar_is_open():
            y, m = today.year, today.month
        title, grid = build(y, m)
        payload = json.dumps(grid, ensure_ascii=False, separators=(",", ":"))
        # Сверяемся с тем, что реально лежит в eww: после перезагрузки
        # демона переменные обнуляются, и сетку надо отдать заново.
        if payload == eww_get("cal_grid"):
            save_state(y, m)
            return
        save_state(y, m)
        eww_update(title, payload)
        return

    if cmd != "nav" or len(sys.argv) < 3:
        print(__doc__, file=sys.stderr)
        sys.exit(1)

    action = sys.argv[2]
    if action in ("prev", "up"):
        y, m = shift(y, m, -1)
    elif action in ("next", "down"):
        y, m = shift(y, m, 1)
    elif action == "prev-year":
        y -= 1
    elif action == "next-year":
        y += 1
    elif action == "today":
        y, m = today.year, today.month
    else:
        sys.exit(1)

    y = max(1, min(9999, y))
    title, grid = build(y, m)
    payload = json.dumps(grid, ensure_ascii=False, separators=(",", ":"))
    save_state(y, m)
    eww_update(title, payload)


if __name__ == "__main__":
    main()
