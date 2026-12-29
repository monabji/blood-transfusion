#!/bin/sh
# Cuts the film clips and stills used on the pages into public/media.
# SRC holds the launch film's rendered shots and FILM is the finished film. FRAMES holds the
# denoised frames of art/press.blood that art/render.sh makes. All three are only read.
set -eu
cd "$(dirname "$0")/.."
SRC="${SRC:-$HOME/.cache/transfusion-video-v2/seg}"
FILM="${FILM:-../video-v2/blood-transfusion-launch-v2.mp4}"
FRAMES="${FRAMES:-$HOME/.cache/transfusion-site/work/frames-clean}"
OUT=public/media
LAST=116
mkdir -p "$OUT"
web="-an -c:v libx264 -preset veryslow -pix_fmt yuv420p -movflags +faststart"
webp="-frames:v 1 -c:v libwebp -quality 82"

# Home: the press. The first frame holds long enough to see what is about to be crushed.
ffmpeg -v error -y -framerate 30 -i "$FRAMES/f%d.png" -vf "tpad=start_mode=clone:start_duration=0.8" $web -crf 21 "$OUT/press.mp4"
ffmpeg -v error -y -i "$FRAMES/f0.png" $webp "$OUT/press-start.webp"
ffmpeg -v error -y -i "$FRAMES/f$LAST.png" $webp "$OUT/press-end.webp"
# Home: the film's title at twice its speed, behind the play button.
ffmpeg -v error -y -i "$SRC/creature.mp4" -vf "trim=start_frame=84:end_frame=372,setpts=(PTS-STARTPTS)/2,fps=30" $web -crf 25 "$OUT/title.mp4"
ffmpeg -v error -y -i "$SRC/creature.mp4" -vf "select='eq(n,371)'" $webp "$OUT/title-end.webp"
# Home: the two bills. They fill to $3.31 and $1.01.
ffmpeg -v error -y -i "$SRC/columns.mp4" -vf "crop=1274:1080:324:0" $web -crf 22 "$OUT/columns.mp4"
ffmpeg -v error -y -i "$SRC/columns.mp4" -vf "select='eq(n,209)',crop=1274:1080:324:0" $webp "$OUT/columns-end.webp"
# How it works: the tower, the press shut on it, and the server hall lit red.
ffmpeg -v error -y -i "$FRAMES/f0.png" -vf "crop=900:1000:870:30" $webp "$OUT/step-send.webp"
ffmpeg -v error -y -i "$FRAMES/f$LAST.png" -vf "crop=972:1080:945:0,scale=900:-2" $webp "$OUT/step-crush.webp"
ffmpeg -v error -y -i "$SRC/flood.mp4" -vf "select='eq(n,60)',hue=h=180,colorchannelmixer=rr=1.25:gg=.3:bb=.34,crop=972:1080:474:0,scale=900:-2" $webp "$OUT/step-read.webp"
# The whole film.
ffmpeg -v error -y -i "$FILM" -c:v libx264 -vf scale=1600:-2 -preset slower -crf 30 -pix_fmt yuv420p -c:a aac -b:a 128k -movflags +faststart "$OUT/film.mp4"
