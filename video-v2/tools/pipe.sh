#!/bin/bash
# pipe.sh shot gen.py from to [chunk]: mesh, trace and denoise a window, in step, keeping few meshes on disk
S=$1; G=$2; A=$3; B=$4; N=${5:-24}; V=~/.cache/transfusion-video-v2; cd $V; mkdir -p final/$S raw/$S sim/$S
(for ((a=A;a<B;a+=N)); do b=$((a+N<B?a+N:B)); L=""; for ((f=a;f<b;f++)); do [ -s final/$S/f$f.png ] || L="$L $f"; done
  while [ $(ls sim/$S | wc -l) -gt $((N*3)) ]; do sleep 1; done; [ -n "$L" ] && tts/qwen/bin/python t/$G sim/$S $L >/dev/null; touch raw/$S.$b.ok; done) &
for ((a=A;a<B;a+=N)); do b=$((a+N<B?a+N:B)); while [ ! -e raw/$S.$b.ok ]; do sleep .5; done; rm raw/$S.$b.ok
  L=""; for ((f=a;f<b;f++)); do [ -s final/$S/f$f.png ] || L="$L,f$f"; done; L=${L#,}; [ -z "$L" ] && continue; rm -f $V/raw/$S/*
  (cd bloodshot; TX_TEX=$V/tex TX_SHOT=$S TX_SIM=$V/sim/$S TX_FROM=$a TX_TO=$b ${EXE:-./target/shots} --stills $V/raw/$S --at $L --json 2>&1 | grep -i "error\|fail\|warn" | head -3)
  tts/qwen/bin/python dn.py final/$S raw/$S/*.png; for ((f=a;f<b;f++)); do rm -f $V/sim/$S/$f.mesh $V/sim/${S}_p/$f.mesh; done; echo "$S $b $(date +%T)"; done; wait
