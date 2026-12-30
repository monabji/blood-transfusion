# The launch film, third cut

19.6 seconds, 1920×1080 at 60 fps: [`blood-transfusion-launch-v3.mp4`](blood-transfusion-launch-v3.mp4).
One unbroken take. An AI agent rises from a pool of blood, gets buried in the junk it rereads, takes a transfusion and
tears itself free. Everything is new: story, picture, score, sound design and narration. Only the narrator's voice returns.

The picture, the type, the score and the sound design are written in [Blood](https://blood-lang.org) and rendered by
[Bloodshot](https://github.com/anomalyco/bloodshot), including the 3D: every frame of the take is path traced.

| Folder | What it does |
|---|---|
| `kit/` | Shared helpers and the clock of the film (`cue.blood`): picture, score and captions all read it |
| `agent/` | The take: head, veins, blood pool, paper, giant figures, the army, the name |
| `score/` | The score, synthesised from scratch at 114 BPM, the sound design and the final mix |
| `film/` | Captions, end card and grade over the take |
| `tools/` | Geometry (`head.py`, `veins.py`, `tape.py`, `extras.py`, `paper.py`), narration, denoise, render queue |

## Build

The tools expect a Bloodshot 0.1.1 checkout in `~/.cache/transfusion-video/bloodshot` and keep their work in
`~/.cache/transfusion-video-v4`. `tools/build.sh agent`, `score` and `film` copy these sources in and build each program.

1. `head.py` sculpts the bust, `veins.py` grows the veins over it, `extras.py` makes the inner glow, `paper.py` prints the
   junk and `tape.py all` winds it round the head and tears it off.
2. `vox.py` speaks the lines in `lines.py`; `voice.py` trims and levels the chosen takes.
3. `TX_B=4 TX_SPP=18 tools/render.sh 0 1176` renders and denoises the take. It picks up where it stopped.
4. `tools/blur.py 0.6` adds motion blur and sets the exposure (needs OpenCV), then `tools/reel.sh reel.mp4` joins the frames.
5. `score <narration folder> mix.wav` writes the soundtrack.
6. `tools/film.sh reel.mp4 mix.wav -o film.mp4` renders the film.
7. `tools/scan.sh film.mp4` runs Bloodshot's flash check and lists the spans it flags. This cut is over its limit of 3 a second in
   the burst, the moves to the giant figures and the wave: flying paper and red digits cross the frame quickly there.

## Where the figures come from

| On screen | Source |
|---|---|
| $3.31 → $1.01, 70% cheaper, 111 of 112 correct | [`BENCHMARKS.md`](../BENCHMARKS.md), Haiku 5.5, 14-turn review; full write-up in [`LONG-SESSIONS.md`](../bench/archive/LONG-SESSIONS.md) |
| 173 µs to clean each request | [`BENCHMARKS.md`](../BENCHMARKS.md), session replay, median |

## Credits

The bust starts from the [MakeHuman](http://www.makehumancommunity.org) base mesh and shape targets (CC0).
Type is Archivo (SIL Open Font License); the printed junk is JetBrains Mono (SIL Open Font License).
