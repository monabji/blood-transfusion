# Phase 5 follow-up · 28 December 2026

Phase 6 remains on hold. The new `--short-cache` option asks Claude Code for five-minute conversation cache entries before it starts. The client still chooses the breakpoints. The proxy leaves the system and tool policy pinned throughout a session. This is useful for continuous jobs where writes would otherwise be priced for one hour. Interactive sessions with long pauses can pay for more rewrites.

## Live coding tasks

The catalog has 24 prompted multi-file bugs with generated context, visible tests and hidden checks. These are Claude Code runs with Haiku 5.5. Each task gets one attempt per mode, plus any transport retries. Cost sums provider-reported input, cache writes, cache reads and output at the proxy's model rates. It measures API-equivalent cost, not a change in a subscription invoice. Time sums all task attempts, including verification, even when multiple jobs ran concurrently. The baseline is the same proxy in passthrough mode.

The [timed comparison](results/phase5-followup/timed.json) interleaved three modes at concurrency three. All 427 streams had a timing sample. There were no retries, failed edits, missing usage taps or fail-open events.

| Mode | Passed | Usage-priced cost | Output tokens | Total seconds | Median TTFT | Request p95 |
|---|---:|---:|---:|---:|---:|---:|
| Passthrough | 22/24 | $0.24116 | 61,831 | 427.9 | 1,233 ms | 933 µs |
| Balanced, 5 min | 23/24 | $0.18223 | 73,961 | 474.2 | 1,354 ms | 1,129 µs |
| Aggressive, 5 min | 23/24 | $0.17462 | 76,748 | 501.1 | 1,474 ms | 1,139 µs |

Aggressive cost 27.59% less in aggregate and less on all 24 paired tasks. Its 95% paired bootstrap interval was 24.11–30.77% lower. Balanced cost 24.44% less and was cheaper on 23 tasks. Both passed the template engine task that passthrough missed. Both also used more output tokens and more turns, with wall time up 10.82% for balanced and 17.12% for aggressive. Neither met the TTFT target. Cache reads covered 80.32%, 80.99% and 78.45% of input respectively across these short, independent tasks.

The [pilot](results/phase5-followup/pilot.json) used the short-cache implementation before the timing fix. Aggressive with five-minute caching cost less on 24/24 tasks ($0.24864 to $0.17634 overall, down 29.1%). It passed 22/24 versus 23/24 and took 497.5 versus 459.8 seconds. Only the compressed arm failed the template engine task in that pair. The pilot's first-body-chunk metric cannot measure generated TTFT.

The [lifetime-only control](results/phase5-followup/ttl-control.json) ran separately with two concurrent jobs and no payload changes. It cost $0.17758, passed 22/24 and took 436.0 seconds. This control indicates that the shorter lifetime can account for much of the cost improvement. The runs do not isolate a causal savings percentage for compression.

The timed runs used build `87c651b`. A streaming measurement ends at the chunk completing the first nonempty text, reasoning or tool fragment. It excludes heartbeats and usage preambles. Proxy time includes local preparation and passive response work across the entire stream, excluding network waits. Further local optimizations below postdate these live runs.

## Cache integrity

The [offline replay](results/phase5-followup/prefix.json) checks 37 breakpoints in each mode over 15 turns with a restart at turn eight. All four modes had zero prefix breaks and zero fail-open events. The stateless baseline broke nine prefixes in balanced and aggressive modes.

The [live audit](results/phase5-followup/bench2_cache_audit.json) ran 15 turns per arm with normal tool loading and a separate priming turn. [Provider usage](results/phase5-followup/bench2_cache_requests.json) gives cache-read shares of 96.36% direct, 96.54% passthrough, 96.79% safe, 96.99% balanced and 96.40% aggressive. The denominator is all input including writes. The first request started with 13.96% to 31.02% cached, outside the comparability tolerance. Do not use this audit to claim savings or speedups. It ran during development and the executable was briefly replaced during the audit. Its timing fields are unsuitable for comparisons.

## Release checks

Blood 0.0.24, Ryzen 9 9955HX, performance governor, shared host. Paired local runs compare `89efc54` to `9feea2f`. The initial power-saving run is excluded from speed comparisons because the CPU frequency ceiling changed during the session.

| p95, µs | Before | After |
|---|---:|---:|
| 200 KB source slicer | 317 | 176 |
| 200 KB cold balanced pipeline | 489 | 338 |
| 100–250 KiB balanced replay | 543 | 472 |
| 1–2 MiB balanced replay | 4,224 | 3,643 |
| Full 500-payload balanced replay | 1,647 | 1,615 |
| Growing 2 MiB session, warm | 373 | 354 |
| Growing 2 MiB session, cold isolated | 10,873 | 10,209 |

[Spike timings](results/phase5-followup/spike.txt) list the baseline first. [Replay](results/phase5-followup/replay.json) used five iterations after one warmup. All 500 payload hashes matched the baseline with no fail-open events. [Cross-engine parity](results/phase5-followup/parity.txt) passed for all three compression modes against Node and Python. The 81.7% byte reduction is unchanged. It does not establish a 50–65% reduction in newly billed tool tokens. [Growth](results/phase5-followup/growth.json) checks identical output while advancing sessions and isolates cold reprocessing of each transcript. Warm p95 stayed below one millisecond through 2 MiB, but cold and whole-corpus p95 remain above the goal.

## Concurrent sessions

The [16-session loopback test](results/phase5-followup/concurrency.json) compared the starting binary with the optimized code plus a 96 MiB checkpoint budget. Sixteen growing 2 MiB sessions can exhaust the old 48 MiB budget once parsed records and compressed literals are included. The new limit is allocated on demand and allows up to 48 MiB more retained history in process memory. The session count stays at 16.

Across three repeats, the median warm p95 fell from 7.154 to 4.496 ms in memory and from 7.209 to 4.116 ms with SQLite. The corresponding maximum process peaks rose from 305.3 to 311.6 MiB and 393.5 to 395.1 MiB. Both remain above the latency target. The loopback upstream received byte-identical requests. This test uses synchronized bursts and includes contention.

To reproduce, follow the [benchmark commands](README.md) and run `python3 bench/compare_agent_runs.py bench/results/phase5-followup/timed.json`. The paired bootstrap resamples entire tasks with replacement 10,000 times using seed 7. Its interval reflects this task mix only. One run per task cannot establish a one-point accuracy margin, identical model output or production-wide savings.
