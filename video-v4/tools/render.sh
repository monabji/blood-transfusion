#!/bin/bash
# render.sh from to [chunk] : path-traced 1080p frames -> $W/final/f*.png, denoised, resumable.
A=$1; B=$2; N=${3:-24}; export TX_HOME=~/.cache/transfusion-video-v4 TX_SPP=${TX_SPP:-28}; W=$TX_HOME
cd ~/.cache/transfusion-video/bloodshot; mkdir -p $W/final
for ((a=A;a<B;a+=N)); do
  b=$((a+N<B?a+N:B)); L=""
  for ((f=a;f<b;f++)); do [ -s $W/final/f$f.png ] || L="$L,f$f"; done; L=${L#,}; [ -z "$L" ] && continue
  R=$W/raw/c$a; mkdir -p $R
  TX_FROM=$a TX_TO=$b $W/bin/agent --stills $R --at $L --json 2>&1 | grep -iE "error|fail" | tail -3
  DN=1 nice ~/.cache/transfusion-video/tts/qwen/bin/python ~/.t3/projects/blood-transfusion/video-v4/tools/dn.py $W/final $R/*.png && rm -r $R
  echo "$b $(date +%T) $(ls $W/final | wc -l)"
done
