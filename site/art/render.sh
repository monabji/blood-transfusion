#!/bin/sh
# Renders the two scenes made for this site, then cuts everything into public/media.
# stream.blood is a loop of 192 frames and takes about fifteen minutes. press.blood gives two stills.
# BLOODSHOT is a Bloodshot 0.1.1 checkout with ../video-v2 copied into src/examples/studies.
# DENOISE is the film's denoiser, called as: DENOISE out_dir in.png...
set -eu
cd "$(dirname "$0")/.."
BLOODSHOT="${BLOODSHOT:-$HOME/.cache/transfusion-site/bloodshot}"
WORK="${WORK:-$HOME/.cache/transfusion-site/work}"
PYTHON="${PYTHON:-$HOME/.cache/transfusion-video-v2/tts/qwen/bin/python}"
DENOISE="${DENOISE:-$HOME/.cache/transfusion-video-v2/dn.py}"
FONT="${FONT:-$HOME/.cache/transfusion-video-v2/fonts/jbb.ttf}"
mkdir -p "$WORK/frames" "$WORK/frames-clean" "$WORK/stream-raw" "$WORK/stream-frames"
# The last number is the width of the picture in letters.
"$PYTHON" art/lines.py art/press-lines.txt "$FONT" "$WORK/press-lines.png" 42
"$PYTHON" art/lines.py art/stream-lines.txt "$FONT" "$WORK/stream-lines.png" 66
for shot in press stream; do
  mkdir -p "$BLOODSHOT/src/examples/studies/$shot"
  cp "art/$shot.blood" "$BLOODSHOT/src/examples/studies/$shot/main.blood"
  (cd "$BLOODSHOT" && ./scripts/bloodshot build "src/examples/studies/$shot/main.blood")
done
PRESS_LINES="$WORK/press-lines.png" "$BLOODSHOT/target/press" --stills "$WORK/frames" --at f0,f116
"$PYTHON" "$DENOISE" "$WORK/frames-clean" "$WORK/frames/f0.png" "$WORK/frames/f116.png"
STREAM_LINES="$WORK/stream-lines.png" "$BLOODSHOT/target/stream" --stills "$WORK/stream-raw" --at "$(seq -f 'f%g' -s, 0 191)"
"$PYTHON" "$DENOISE" "$WORK/stream-frames" $(seq -f "$WORK/stream-raw/f%g.png" 0 191)
sh art/media.sh
