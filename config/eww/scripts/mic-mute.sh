#!/usr/bin/env bash
# Состояние микрофона по умолчанию: muted | unmuted
if wpctl get-volume @DEFAULT_AUDIO_SOURCE@ 2>/dev/null | grep -q '\[MUTED\]'; then
  echo muted
else
  echo unmuted
fi
