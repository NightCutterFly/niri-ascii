#!/usr/bin/env bash
wpctl get-volume @DEFAULT_AUDIO_SINK@ 2>/dev/null |
  awk '/Volume:/ {v=int($2*100+0.5); if(v<0)v=0; if(v>100)v=100; print v; found=1; exit} END {if(!found) print 0}'
