#!/usr/bin/env bash

brightnessctl -c backlight -m 2>/dev/null |
awk -F, '
  NR == 1 {
    v = $4
    sub(/%$/, "", v)
    if (v ~ /^[0-9]+$/) print v
    else print 0
    found = 1
    exit
  }
  END {
    if (!found) print 0
  }
'
