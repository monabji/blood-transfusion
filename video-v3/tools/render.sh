#!/bin/bash
# render.sh shot from to [chunk] : path-traced frames -> $V/final/<shot>/f*.png (OIDN denoised), resumable.
S=$1; A=$2; B=$3; N=${4:-24}; V=~/.cache/transfusion-video-v3; exec 9>/tmp/tx3-$S.lock; flock 9
cd ~/.cache/transfusion-video/bloodshot; mkdir -p $V/raw/$S $V/final/$S
for ((a=A;a<B;a+=N)); do b=$((a+N<B?a+N:B)); L=""; for ((f=a;f<b;f++)); do [ -s $V/final/$S/f$f.png ] || L="$L,f$f"; done; L=${L#,}; [ -z "$L" ] && continue
 rm -f $V/raw/$S/*; TX_SHOT=$S TX_TEX=$V/tex $V/bin/spin --stills $V/raw/$S --at $L --json | tail -c 120
 (cd $V && DN=1 nice ~/.cache/transfusion-video/tts/qwen/bin/python ~/.t3/projects/blood-transfusion/video-v3/tools/dn.py final/$S raw/$S/*.png); echo "$S $b done $(date +%T)"; done
