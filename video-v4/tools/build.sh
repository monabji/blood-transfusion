#!/bin/bash
# sync the v4 film sources into the bloodshot checkout, build one program, keep the binary
B=~/.cache/transfusion-video/bloodshot; R=~/.t3/projects/blood-transfusion/video-v4
rsync -a --delete --exclude tools --exclude '*.md' --exclude '*.mp4' --exclude __pycache__ $R/ $B/src/examples/studies/
cd $B; ./scripts/bloodshot build src/examples/studies/$1/main.blood 2>&1 | tail -${2:-40}; s=${PIPESTATUS[0]}
[ $s = 0 ] && cp target/$1 ~/.cache/transfusion-video-v4/bin/$1; exit $s
