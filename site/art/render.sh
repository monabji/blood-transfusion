#!/bin/sh
# Renders the two pictures made for this site, then cuts everything into public/media.
# paper.blood is a still. press.blood is 117 frames and takes about ten minutes.
# BLOODSHOT is a Bloodshot 0.1.1 checkout with ../video-v2 copied into src/examples/studies.
# DENOISE is the film's denoiser, called as: DENOISE out_dir in.png...
set -eu
cd "$(dirname "$0")/.."
SITE=$PWD
BLOODSHOT="${BLOODSHOT:-$HOME/.cache/transfusion-site/bloodshot}"
WORK="${WORK:-$HOME/.cache/transfusion-site/work}"
PYTHON="${PYTHON:-$HOME/.cache/transfusion-video-v2/tts/qwen/bin/python}"
DENOISE="${DENOISE:-$HOME/.cache/transfusion-video-v2/dn.py}"
FONT="${FONT:-$HOME/.cache/transfusion-video-v2/fonts/jbb.ttf}"
mkdir -p "$WORK/raw" "$WORK/clean" "$WORK/frames" "$WORK/frames-clean" public/media
"$PYTHON" art/lines.py art/press-lines.txt "$FONT" "$WORK/press-lines.png"
for shot in paper press; do
  mkdir -p "$BLOODSHOT/src/examples/studies/$shot"
  cp "art/$shot.blood" "$BLOODSHOT/src/examples/studies/$shot/main.blood"
  (cd "$BLOODSHOT" && ./scripts/bloodshot build "src/examples/studies/$shot/main.blood")
done
"$BLOODSHOT/target/paper" --stills "$WORK/raw" --at f0
"$PYTHON" "$DENOISE" "$WORK/clean" "$WORK/raw/f0.png"
ffmpeg -v error -y -i "$WORK/clean/f0.png" -c:v libwebp -quality 86 "$SITE/public/media/paper.webp"
PRESS_LINES="$WORK/press-lines.png" "$BLOODSHOT/target/press" --stills "$WORK/frames" --at "$(seq -f 'f%g' -s, 0 116)"
"$PYTHON" "$DENOISE" "$WORK/frames-clean" $(seq -f "$WORK/frames/f%g.png" 0 116)
sh art/media.sh
