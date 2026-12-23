#!/usr/bin/env bash

## Author  : Aditya Shakya (adi1090x)
## Github  : @adi1090x
#
## Applets : Screenshot

# Import Current Theme
source "$HOME"/.config/rofi/applets/shared/theme.bash
theme="$type/$style"

# Theme Elements
prompt='Screenshot'
mesg="DIR: `xdg-user-dir PICTURES`/Screenshots"

if [[ "$theme" == *'type-1'* ]]; then
	list_col='1'
	list_row='5'
	win_width='400px'
elif [[ "$theme" == *'type-3'* ]]; then
	list_col='1'
	list_row='5'
	win_width='120px'
elif [[ "$theme" == *'type-5'* ]]; then
	list_col='1'
	list_row='5'
	win_width='520px'
elif [[ ( "$theme" == *'type-2'* ) || ( "$theme" == *'type-4'* ) ]]; then
	list_col='5'
	list_row='1'
	win_width='670px'
fi

# Options
layout=`cat ${theme} | grep 'USE_ICON' | cut -d'=' -f2`
if [[ "$layout" == 'NO' ]]; then
	option_1=" Capture Desktop"
	option_2=" Capture Area"
	option_3=" Capture Window"
	option_4=" Capture in 5s"
	option_5=" Capture in 10s"
else
	option_1=""
	option_2=""
	option_3=""
	option_4=""
	option_5=""
fi

# Rofi CMD
rofi_cmd() {
	rofi -theme-str "window {width: $win_width;}" \
		-theme-str "listview {columns: $list_col; lines: $list_row;}" \
		-theme-str 'textbox-prompt-colon {str: "";}' \
		-dmenu \
		-p "$prompt" \
		-mesg "$mesg" \
		-markup-rows \
		-theme ${theme}
}

# Pass variables to rofi dmenu
run_rofi() {
	echo -e "$option_1\n$option_2\n$option_3\n$option_4\n$option_5" | rofi_cmd
}

# Screenshot
time="$(date +%Y-%m-%d-%H-%M-%S)"
dir="$(xdg-user-dir PICTURES 2>/dev/null || echo "$HOME/Pictures")/Screenshots"
file="Screenshot_${time}.png"

mkdir -p "$dir"

notify_shot() {
	if command -v notify-send >/dev/null 2>&1; then
		notify-send -u low "Screenshot" "$1"
	elif command -v dunstify >/dev/null 2>&1; then
		dunstify -u low --replace=699 "$1"
	fi
}

# notify and view screenshot
notify_view() {
	if [[ -e "$dir/$file" ]]; then
		notify_shot "Saved & copied: $file"
	else
		notify_shot "Screenshot cancelled."
	fi
}

# Copy screenshot to clipboard
copy_shot () {
	if command -v wl-copy >/dev/null 2>&1; then
		wl-copy < "$dir/$file"
	elif command -v xclip >/dev/null 2>&1; then
		xclip -selection clipboard -t image/png < "$dir/$file"
	fi
}

# countdown
countdown () {
	for sec in $(seq "$1" -1 1); do
		notify_shot "Taking shot in : $sec"
		sleep 1
	done
}

take_full () {
	if command -v grim >/dev/null 2>&1; then
		grim "$dir/$file" && copy_shot
	elif command -v maim >/dev/null 2>&1; then
		maim -u -f png "$dir/$file" && copy_shot
	fi
}

# take shots
shotnow () {
	sleep 0.5 && take_full
	notify_view
}

shot5 () {
	countdown '5'
	sleep 1 && take_full
	notify_view
}

shot10 () {
	countdown '10'
	sleep 1 && take_full
	notify_view
}

shotwin () {
	if command -v niri >/dev/null 2>&1; then
		niri msg action screenshot-window
	else
		take_full
		notify_view
	fi
}

shotarea () {
	if command -v grim >/dev/null 2>&1 && command -v slurp >/dev/null 2>&1; then
		geom="$(slurp 2>/dev/null || true)"
		[[ -n "$geom" ]] && grim -g "$geom" "$dir/$file" && copy_shot
	elif command -v maim >/dev/null 2>&1; then
		maim -u -f png -s -b 2 -c 0.35,0.55,0.85,0.25 -l "$dir/$file" && copy_shot
	fi
	notify_view
}

# Execute Command
run_cmd() {
	if [[ "$1" == '--opt1' ]]; then
		shotnow
	elif [[ "$1" == '--opt2' ]]; then
		shotarea
	elif [[ "$1" == '--opt3' ]]; then
		shotwin
	elif [[ "$1" == '--opt4' ]]; then
		shot5
	elif [[ "$1" == '--opt5' ]]; then
		shot10
	fi
}

# Actions
chosen="$(run_rofi)"
case ${chosen} in
    $option_1)
		run_cmd --opt1
        ;;
    $option_2)
		run_cmd --opt2
        ;;
    $option_3)
		run_cmd --opt3
        ;;
    $option_4)
		run_cmd --opt4
        ;;
    $option_5)
		run_cmd --opt5
        ;;
esac


