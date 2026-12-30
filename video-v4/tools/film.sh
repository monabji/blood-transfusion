#!/bin/bash
# film.sh reel mix args... : run the 2D film
W=~/.cache/transfusion-video-v4; export TX_REEL=$1 TX_MIX=$2 TX_FONTS=$W/fonts; shift 2; cd ~/.cache/transfusion-video/bloodshot; $W/bin/film "$@"
