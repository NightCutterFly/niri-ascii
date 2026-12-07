#!/usr/bin/env bash
if wpctl get-volume @DEFAULT_AUDIO_SINK@ 2>/dev/null | grep -q '\[MUTED\]'; then
  echo muted
else
  echo unmuted
fi
