#!/bin/bash
# reel.sh out.mp4 [frames folder] : join the finished frames into one intra-only reel the film can seek.
W=${TX_HOME:-~/.cache/transfusion-video-v4}; D=${2:-$W/blur}
ffmpeg -v error -y -framerate 60 -start_number 0 -i $D/f%d.png -frames:v 1176 -vf "scale=1920:1080:out_color_matrix=bt709:out_range=tv,format=yuv420p" -c:v libx264 -preset fast -crf 9 -g 1 -bf 0 -color_primaries bt709 -color_trc bt709 -colorspace bt709 -color_range tv $1
