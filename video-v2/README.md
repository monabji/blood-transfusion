# The launch film, second cut

95 seconds, 3840×2160 at 60 fps, with a 1080p copy in [`blood-transfusion-launch-v2.mp4`](blood-transfusion-launch-v2.mp4). Same story, voice and figures as the [first cut](../video/README.md), with a new title,
a new slice, a new ending and burning red type. Picture, type, score and sound design are written in
[Blood](https://blood-lang.org) with [Bloodshot](https://github.com/anomalyco/bloodshot).

| Folder | What it does |
|---|---|
| `kit/` | Shared helpers, the clock of the film (`cue.blood`) and the shot table (`reel.blood`) |
| `bake/` | Liquid simulations: the falling drop and the flood |
| `shots/` | Every path-traced shot. `TX_SHOT` picks one. New here: `creature` (the title), `slice` and `pool` (the ending) |
| `sound/` | Score, sound design and the final mix |
| `film/` | The edit: plates, type, heart monitor, soundtrack |
| `tools/` | Living-blood meshes (`goo.py`, `creature.py`, `pool.py`), render queue, denoise, conform, textures, narration |

## Build

Copy this folder's contents to `src/examples/studies/` in a Bloodshot 0.1.1 checkout, apply
`tools/bloodshot-patch-cap.diff` on Linux (it raises the vertex cap for the liquid title), then:

```sh
./scripts/bloodshot build src/examples/studies/bake/main.blood
./scripts/bloodshot build src/examples/studies/shots/main.blood
./scripts/bloodshot build src/examples/studies/sound/main.blood
./scripts/bloodshot build src/examples/studies/film/main.blood
```

1. `bake crown sim/crown 1000` and `bake flood sim/flood 28` simulate the liquids.
2. `tools/render.sh` renders each shot to stills and denoises them. `flood` runs with `TX_LEAD=48`, `bullet` with
   `TX_FREEZE=64` on the `crown` simulation. `tools/blur.py <shot> <shutter>` adds motion blur (flood, drop and near
   .4, vials and power .5). `tools/conform.py` grades the shots and joins them into one reel.
3. The three new shots run at 60 pictures a second. `tools/tex2.py` prints `src/compress/slicer.blood` onto the tower.
   `tools/pipe.sh creature creature.py 0 436` and `tools/pipe.sh pool pool.py 0 500` mesh, trace and denoise in step.
   `tools/flat.sh slice 0 145` then `TX_TAPS=8 tools/flat.sh slice 145 440` render the slice; the second half samples the
   shutter eight times for the flying characters. `tools/conform.py creature slice pool` joins them into the reel, and
   reads the shots carried over from the first cut from its cache. It also exposes the climb up the tower across three pictures,
   which keeps it clear of the flash limit.
4. `sound <narration folder> mix.wav` writes the soundtrack.
5. `film -o film.mp4` with `TX_REEL`, `TX_MIX` and `TX_FONTS` set renders the film; `tools/segments.sh` does it in four
   pieces at once. Check the result with `bloodshot qa --video film.mp4 --max-flashes 3`.

## Where the figures come from

| On screen | Source |
|---|---|
| $3.31 → $1.01, 70% cheaper, 111 of 112 correct both times, 294,350 tokens (mean session peak) | [`bench/LONG-SESSIONS.md`](../bench/LONG-SESSIONS.md), Claude Haiku 5.5 |
| 81.7% less payload, 173 µs median, 18.7× and 42.6× at p95 | Bench 1, `balanced` |
| 0 prefix breaks across 37 cache breakpoints | Bench 2A |

| 10 of 10 requested functions kept whole | [`bench/COVERAGE.md`](../bench/COVERAGE.md), the ten definitions the review prompt names |
| The code on the tower, its line numbers and the omitted marker | [`src/compress/slicer.blood`](../src/compress/slicer.blood), lines 85–156 taken out |

Bench 1 and 2A are in the repository [README](../README.md#earlier-phase-5-benchmarks).
