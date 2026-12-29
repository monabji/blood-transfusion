#!/bin/bash
# flat.sh shot from to chunk : shots without baked meshes; resumable
S=$1; A=$2; B=$3; N=${4:-24}; V=~/.cache/transfusion-video-v2; cd $V; mkdir -p final/$S raw/$S
for ((a=A;a<B;a+=N)); do b=$((a+N<B?a+N:B)); L=""; for ((f=a;f<b;f++)); do [ -s final/$S/f$f.png ] || L="$L,f$f"; done; L=${L#,}; [ -z "$L" ] && continue; rm -f $V/raw/$S/*
 (cd bloodshot; TX_TEX=$V/tex TX_SHOT=$S TX_SIM=$V/sim/none $EXE --stills $V/raw/$S --at $L --json 2>&1 | grep -i "error" | head -3); tts/qwen/bin/python dn.py final/$S raw/$S/*.png; echo "$S $b $(date +%T)"; done
