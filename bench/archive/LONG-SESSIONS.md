# What happens after the first file read?

December 28, 2026 · Balanced against passthrough through the same local proxy in each pair.

![Average peak prompt by turn](charts/long-sessions.svg)

## Live review

Each session asks ten questions about entire CPython modules, then four about previously unnamed functions in those modules. Python's AST supplies the answer key. Each pair uses the same questions. Repeated runs measure variability on those questions, so the intervals describe these workloads only.

| Metric | [Claude Code + Haiku 5.5](results/long-edits/haiku.json) | [Codex + GPT-6 Luna](results/long-edits/luna.jsonl) |
|---|---:|---:|
| Complete pairs | 8 | 4 |
| Cost at project rates | $3.3119 → $1.0051 | $0.0972 → $0.0712 |
| Cost reduction, paired 95% interval | 69.7% (58.3–82.7%) | 26.8% (17.8–33.8%) |
| Correct answers | 111 → 111 of 112 | 49 → 54 of 56 |
| Total agent time | 759 → 769 s | 287 → 320 s |
| Requests | 274 → 307 | 109 → 118 |
| Mean session peak, tokens | 294,350 → 123,596 | 91,381 → 63,078 |
| Uncached input | 747 → 816 | 337,679 → 224,496 |
| Cache writes | 2,283,202 → 917,187 | 0 → 0 |
| Cache reads | 45,546,452 → 23,729,177 | 6,165,064 → 4,677,998 |
| Output | 30,657 → 37,258 | 3,647 → 3,926 |
| Request preparation p95 | 1.115 → 1.653 ms | 0.232 → 0.905 ms |

Haiku used the same five-minute cache setting in both arms. Requests above its 100K price threshold fell from 203 to 87. At the ordinary tier throughout, those token counts would cost $0.7563 and $0.3707. The older [three-pair study](PRELAUNCH.md) found 47.7% savings. Agent tool choices varied, so the difference cannot be assigned to one code change.

The four revisits per Haiku session cost $0.4846 → $0.3520 overall, down 27.4%. They took 157 → 188 seconds and 32 → 66 requests. Luna revisits cost $0.0264 → $0.0218, with 76 → 89 seconds and 28 → 33 requests. Markers now identify hidden functions by line. A cheaper return still often requires a second call.

Codex 0.180.0 truncated the original modules before the proxy could see the complete files. For Luna we used ten smaller modules under 39,000 bytes from CPython 3.14.8, fixed in [the runner](run_luna.py). Compare arms within a model. Luna never crossed 100K. Its configured price tier starts above 272K. The new decoder recognizes a single literal `cat` returned through Codex's `exec` custom tool, preserves the timing header, and skips truncated, transformed and mixed results. Other command shapes may pass through unchanged.

## Live editing baseline

[Four complete pairs](results/long-edits/edits.jsonl) each ran seven consecutive fixes in an isolated checkout. We reversed upstream source fixes, kept the original regression tests, graded each turn, then reran the targeted suites against a clean reference. The [task pool](edit_tasks.json) has 60 bugs. This run used 28.

| Repository | Correct in each arm | Passthrough | Balanced |
|---|---:|---:|---:|
| Click | 7/7 | $0.0214 | $0.0259 |
| Jinja | 7/7 | $0.0200 | $0.0235 |
| NetworkX | 6/7 | $0.0277 | $0.0334 |
| Rich | 7/7 | $0.0294 | $0.0380 |
| Total | 27/28 | $0.0985 | $0.1208 |

The editing binaries predate support for Codex custom file reads. Neither arm removed bytes. Balanced used 214 requests versus 193, 38,327 output tokens versus 30,577, and 1,117 seconds versus 924. Input went from 187,176 to 214,599 uncached tokens and 6,448,072 to 8,020,907 cached. The observed 22.7% cost increase (paired interval 18.5–27.2%) therefore cannot establish a compression effect. Both arms missed the same NetworkX task. Neither modified tests or introduced additional failures relative to the reference and unsolved case. Six Rich suite failures were also present on the clean reference.

**Editing savings remain unproven.** These sessions used many targeted reads. Explicit ranges always pass through. A fresh matched editing study on the current decoder is needed before claiming a benefit for general coding.

## Accounting and exclusions

Prices use [project rates](../src/metrics/pricing.blood) and per-request provider usage, including input, cache reads and writes, output and follow-ups. They express API-equivalent cost. Subscription invoices can differ. Times sum wall time for agent turns, including CLI startup and retries within each completed turn, excluding benchmark setup and external grading. The [comparison](compare_sessions.py) resamples whole pairs 20,000 times with seed 1 and compares ratios of summed totals. The small samples do not establish general accuracy or speed gains.

We kept one complete pair per repository from the first batch that completed both arms for it. Rich came from the first batch, the other three from the retry batch. Rate limits and a dropped connection interrupted other attempts. Their complete usage was unavailable. The figures exclude those attempts, smoke tests and pilots, so they cannot measure the total quota spent on the experiment. No Sonnet results are included. The Luna measurements used a loopback path adapter for the ChatGPT backend. The native proxy now handles that route. A separate two-turn smoke test verified both arms on the native path.

## Local verification

OpenCode 2.6.7 used a scripted local Chat Completions provider. Reading `uuid.py` reduced 43,339 bytes to 20,588. An explicit 900-line range stayed byte-identical at 38,862 bytes. This measures client compatibility, with no model quality or cost claim.

The [repository scan](results/long-edits/source-scan.json) pinned 30 checkouts. Of 4,200 candidate files across 28 qualifying projects, one was unreadable as text. Balanced sliced 2,357 files, compacted two as junk and left 39 with credential matches whole. Numbered source fell from 232,431,849 to 105,471,281 bytes (54.6%). These are bytes from an offline pass, independent of billing.

The [long offline replay](results/long-edits/delay.json) sent 500 requests per arm. Balanced preparation p95 was 0.990 ms overall and 1.407 ms on 101 noninitial requests with a store wait. In the [smaller replay](results/long-edits/delay-small.json), 223 noninitial requests between 180 and 220 KB had p95 of 0.098 ms, but the ten in that bucket with a store wait reached 1.036 ms. Across all 480 requests it was 1.036 ms. Neither replay failed open. These timings include request preparation before upstream I/O. They exclude network time and response streaming. The sub-millisecond target is still open for fresh writes and the large Haiku review sessions.

## Reproduction

From the repository root, build the release binary with Blood 0.0.24. These checks need no paid model calls. The source scan expects local Git checkouts named as in the revision map, with the corresponding commits checked out. The OpenCode smoke test uses the installed executable, an isolated home and Python 3.14.8's standard library.

```sh
blood check && blood lint && blood test && blood build --release -o ./transfusion
python3 bench/verify_parity.py
python3 bench/opencode_smoke.py
python3 bench/scan_repos.py --root ~/.cache/tf-repos --out /tmp/source-scan.json
python3 bench/proxy_delay.py --sessions 16 --limit 180000 --requests 30 --out /tmp/small.json
python3 bench/proxy_delay.py --sessions 5 --requests 100 --out /tmp/long.json
for result in haiku.json luna.jsonl edits.jsonl; do
  python3 bench/compare_sessions.py bench/results/long-edits/"$result"
done
python3 bench/draw_long_sessions.py
```

Live runs consume quota. Luna requires Linux, bubblewrap, a signed-in Codex CLI, and the local repositories and virtual environments created by [edit_tasks.py](edit_tasks.py) for editing. Verify the pinned commits are present before running. Use a new output file for each build. A rerun with the same output resumes completed sessions.

```sh
python3 bench/run_long_session.py --cache-ttl 5m --rounds 8 --out /tmp/haiku.json
python3 bench/run_luna.py --rounds 4 --out /tmp/luna.jsonl
python3 bench/run_luna.py --repos jinja,click,rich,networkx --rounds 1 --tasks 7 --out /tmp/edits.jsonl
```
