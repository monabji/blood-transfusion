# seg.sh out.mp4 crf : the film in four pieces at once, joined, with the master audio
cd ~/.cache/transfusion-video-v2; mkdir -p seg; C=(0 1430 2860 4280 5700)
for k in 0 1 2 3; do ./film.sh -o $PWD/seg/$k.mp4 --from f${C[k]} --to f${C[k+1]} --no-audio --crf $2 >seg/$k.log 2>&1 & done; wait
for k in 0 1 2 3; do echo "file '$PWD/seg/$k.mp4'"; done > seg/list.txt; tail -qn1 seg/*.log | cut -c1-160
ffmpeg -v error -y -f concat -safe 0 -i seg/list.txt -i mix/mix.wav -map 0:v -map 1:a -af "atrim=0:95,afade=t=out:st=94.75:d=0.25" -c:v copy -c:a aac -b:a 320k -movflags +faststart $1; ffprobe -v error -show_entries stream=nb_frames,duration -of compact $1
