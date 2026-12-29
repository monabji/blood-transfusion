#!/bin/sh
# Cuts the film clips and stills used on the pages into public/media.
# SRC holds the launch film's rendered shots and FILM is the finished film. FRAMES and STREAM
# hold the denoised frames that art/render.sh makes. All of them are only read.
set -eu
cd "$(dirname "$0")/.."
SRC="${SRC:-$HOME/.cache/transfusion-video-v2/seg}"
FILM="${FILM:-../video-v2/blood-transfusion-launch-v2.mp4}"
FRAMES="${FRAMES:-$HOME/.cache/transfusion-site/work/frames-clean}"
STREAM="${STREAM:-$HOME/.cache/transfusion-site/work/stream-frames}"
OUT=public/media
mkdir -p "$OUT"
web="-an -c:v libx264 -preset veryslow -pix_fmt yuv420p -movflags +faststart"
webp="-frames:v 1 -c:v libwebp -quality 82"

# Home: the junk running into the blood. Frame 30 has all three lines easy to read.
ffmpeg -v error -y -framerate 30 -i "$STREAM/f%d.png" $web -crf 22 "$OUT/stream.mp4"
ffmpeg -v error -y -i "$STREAM/f30.png" $webp "$OUT/stream.webp"
# Home: the film's title at twice its speed, behind the play button.
ffmpeg -v error -y -i "$SRC/creature.mp4" -vf "trim=start_frame=84:end_frame=372,setpts=(PTS-STARTPTS)/2,fps=30" $web -crf 25 "$OUT/title.mp4"
ffmpeg -v error -y -i "$SRC/creature.mp4" -vf "select='eq(n,371)'" $webp "$OUT/title-end.webp"
# How it works: the tower, the press shut on it, and the server hall lit red.
ffmpeg -v error -y -i "$FRAMES/f0.png" -vf "crop=900:1000:870:30" $webp "$OUT/step-send.webp"
ffmpeg -v error -y -i "$FRAMES/f116.png" -vf "crop=972:1080:945:0,scale=900:-2" $webp "$OUT/step-crush.webp"
ffmpeg -v error -y -i "$SRC/flood.mp4" -vf "select='eq(n,60)',hue=h=180,colorchannelmixer=rr=1.25:gg=.3:bb=.34,crop=972:1080:474:0,scale=900:-2" $webp "$OUT/step-read.webp"
# The whole film.
ffmpeg -v error -y -i "$FILM" -c:v libx264 -vf scale=1600:-2 -preset slower -crf 30 -pix_fmt yuv420p -c:a aac -b:a 128k -movflags +faststart "$OUT/film.mp4"
