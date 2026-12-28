#!/bin/bash
# render.sh exe shot sim from to chunk : final frames -> final/<shot>/f*.png (denoised), resumable
EXE=$1; exec 9>/tmp/tx-shot-$2.lock; flock 9; EXE=$1; S=$2; SIM=$3; A=$4; B=$5; N=${6:-30}; R=~/.cache/transfusion-video; cd $R/bloodshot; mkdir -p $R/raw/$S $R/final/$S
for ((a=A;a<B;a+=N)); do b=$((a+N<B?a+N:B)); L=""; for ((f=a;f<b;f++)); do [ -s $R/final/$S/f$f.png ] || L="$L,f$f"; done; L=${L#,}; [ -z "$L" ] && continue
 rm -f $R/raw/$S/*; TX_SHOT=$S TX_SIM=../sim/$SIM TX_FROM=$a TX_TO=$b $EXE --stills $R/raw/$S --at $L --json | tail -c 200
 (cd $R && DN=1 nice tts/qwen/bin/python dn.py final/$S raw/$S/*.png); echo "$S $b done $(date +%T)"; done
