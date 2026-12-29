# TRANSFUSION — Phase 5 Benchmark Report

> **Generated:** 2026-12-28 UTC · **Generator:** `bench/generate_report.py` (100% computed from raw JSON/CSV artifacts, zero hardcoded numbers)

> [!WARNING]
> **Do not quote the Benchmark 2C cost results as savings.** The run is not a fair comparison: it ran Claude Code with `--tools Read`. That removes ToolSearch, so every request carried all MCP tool schemas, which a normal session defers. The baseline is inflated, and most of what `aggressive` removed was schemas that normal users never send.
>
> **The recorded costs were also wrong.** They ignored Claude Haiku 5.5's 5× price for prompts over 100,000 tokens. Recomputed from per-request tokens: `passthrough` $0.0372 → **$0.1175** · `safe` $0.0382 → **$0.0813** · `balanced` $0.0373 → **$0.0651** · `aggressive` $0.0330 → **$0.0330**. The gaps between modes look larger now only because the inflated prompts sat close to that threshold. They are not savings a normal session would see.

## TL;DR Executive Summary

| Metric | Value | Source |
| :--- | :--- | :--- |
| Corpus size reduction (`safe` / `balanced`) | **64.2%** / **81.7%** | Benchmark 1 (`500` payloads, `1,500` samples) |
| Blood overall latency (`balanced`, `session_replay`) | p50 **173 µs** · p95 **1,607 µs (1.61 ms)** (18.7× faster than Node.js, 42.6× faster than Python) | Benchmark 1 |
| Blood `< 1 ms` p95 bucket check (`balanced`) | `10 KiB-25 KiB`: **69 µs** (< 1 ms) · `25 KiB-100 KiB`: **214 µs** (< 1 ms) · `100 KiB-250 KiB`: **519 µs** (< 1 ms) | Benchmark 1 |
| Deterministic 15-turn Anthropic prefix breaks (`balanced`) | **0** Transfusion vs **9** Naive Stateless (37 breakpoints checked, restart @ T8) | Benchmark 2A |
| Live Anthropic prompt-cache hit rate (`claude`, inflated tool prefix) | `passthrough` **98.8%** · `safe` **99.0%** · `balanced` **99.0%** · `aggressive` **96.6%** | Benchmark 2C |
| Live Anthropic session cost and time | **No valid result.** See the warning above. | Benchmark 2C |
| Agent Pass@1 (single run per task and mode) | `passthrough` **22/24** · `safe` **23/24** · `balanced` **23/24** · `aggressive` **22/24** | Benchmark 3 |
| Agent eval cost / summed task wall, all attempts incl. retries (change vs `passthrough`) | `passthrough` **n/a** / 388.8 s · `safe` **n/a** / +2.0% · `balanced` **n/a** / +11.4% · `aggressive` **n/a** / +10.4% | Benchmark 3 |

![Latency Comparison](charts/latency_comparison.svg)
![Cache Integrity](charts/cache_integrity.svg)
![Agent A/B Eval](charts/agent_ab_eval.svg)
![Per-Pass Attribution](charts/pass_attribution.svg)

## Targets

Met or missed describes these recorded runs only. The live comparisons are single runs, so a small difference in either direction may be noise.

| Target | Measured | Result |
| :--- | ---: | :--- |
| Compression p95 below 1 ms on `10kb-25kb` (`balanced`) | 69 µs | met |
| Compression p95 below 1 ms on `25kb-100kb` (`balanced`) | 214 µs | met |
| Compression p95 below 1 ms on `100kb-250kb` (`balanced`) | 519 µs | met |
| No prefix breaks or fail-open events in the deterministic audit | 0 breaks, 0 fail-open | met |
| Live session cost and wall below baseline | no valid run | n/a |
| Agent eval all-attempt cost below passthrough (`safe`) | n/a | n/a |
| Agent eval all-attempt cost below passthrough (`balanced`) | n/a | n/a |
| Agent eval all-attempt cost below passthrough (`aggressive`) | n/a | n/a |
| Agent eval all-attempt wall below passthrough (`safe`) | +2.0% | **missed** |
| Agent eval all-attempt wall below passthrough (`balanced`) | +11.4% | **missed** |
| Agent eval all-attempt wall below passthrough (`aggressive`) | +10.4% | **missed** |
| Agent Pass@1 not below passthrough (`safe`) | 95.8% vs 91.7% | met |
| Agent Pass@1 not below passthrough (`balanced`) | 95.8% vs 91.7% | met |
| Agent Pass@1 not below passthrough (`aggressive`) | 91.7% vs 91.7% | met |

## Environment & Reproducibility

| Property | Value |
| :--- | :--- |
| OS / Kernel / Arch | `Linux` / `7.2.15-1-omarchy` / `x86_64` |
| CPU | `AMD Ryzen 9 9955HX 16-Core Processor` (32 logical cores) |
| Total RAM | 30.60 GiB |
| Power state / Governor | power profile: `performance`, governor: `performance`, freq: `5.35 GHz` |
| Blood binary | `transfusion 0.1.0 (blood)` (8.78 MiB) |
| Node.js runtime + ref | `v26.12.0` (62.89 MiB (62.72 MiB runtime + 166.8 KiB ref)) |
| Python stub + ref | `Python 3.14.8` (79.9 KiB (14.1 KiB stub + 65.8 KiB ref; excludes libpython/stdlib)) |
| Corpus | `bench/data/corpus_500.jsonl` (payloads=500, warmup=1, iters=3, session_replay samples=1,500) |

## Benchmark 1 — Microbenchmark (Blood vs. Node.js vs. Python)

### Overall Summary (`session_replay` and `cold_isolated`)

| Mode | Engine | Scope | Samples | p50 (µs) | p95 (µs) | p99 (µs) | Mean (µs) | Peak RSS (MiB) | RSS Source | Determinism | Fail-Open |
| :--- | :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | :--- | :--- | ---: |
| Safe | blood | `session_replay` | 1,500 | 142 | 1,289 | 2,625 | 314 | 200.4 | `VmHWM` | PASS | 0 |
| Safe | blood | `cold_isolated` | 500 | 161 | 1,344 | 2,597 | 341 | 200.4 | `VmHWM` | PASS | 0 |
| Safe | node | `session_replay` | 1,500 | 1,179 | 22,104 | 55,453 | 4,825 | 504.1 | `VmHWM` | PASS | 0 |
| Safe | node | `cold_isolated` | 500 | 1,256 | 21,882 | 52,646 | 4,924 | 504.1 | `VmHWM` | PASS | 0 |
| Safe | python | `session_replay` | 1,500 | 4,665 | 51,540 | 102,375 | 11,324 | 254.7 | `VmHWM` | PASS | 0 |
| Safe | python | `cold_isolated` | 500 | 5,688 | 51,330 | 99,403 | 12,041 | 254.7 | `VmHWM` | PASS | 0 |
| Balanced | blood | `session_replay` | 1,500 | 173 | 1,607 | 3,046 | 401 | 183.8 | `VmHWM` | PASS | 0 |
| Balanced | blood | `cold_isolated` | 500 | 201 | 1,583 | 3,016 | 426 | 183.8 | `VmHWM` | PASS | 0 |
| Balanced | node | `session_replay` | 1,500 | 2,104 | 30,029 | 62,113 | 6,608 | 521.3 | `VmHWM` | PASS | 0 |
| Balanced | node | `cold_isolated` | 500 | 2,186 | 32,221 | 62,687 | 6,834 | 521.3 | `VmHWM` | PASS | 0 |
| Balanced | python | `session_replay` | 1,500 | 6,259 | 68,484 | 152,325 | 17,995 | 258.3 | `VmHWM` | PASS | 0 |
| Balanced | python | `cold_isolated` | 500 | 7,000 | 71,868 | 163,572 | 19,446 | 258.3 | `VmHWM` | PASS | 0 |
| Aggressive | blood | `session_replay` | 1,500 | 195 | 1,583 | 3,014 | 402 | 180.1 | `VmHWM` | PASS | 0 |
| Aggressive | blood | `cold_isolated` | 500 | 217 | 1,601 | 2,972 | 433 | 180.1 | `VmHWM` | PASS | 0 |
| Aggressive | node | `session_replay` | 1,500 | 2,207 | 30,135 | 59,428 | 6,548 | 521.6 | `VmHWM` | PASS | 0 |
| Aggressive | node | `cold_isolated` | 500 | 2,213 | 31,171 | 60,519 | 6,583 | 521.6 | `VmHWM` | PASS | 0 |
| Aggressive | python | `session_replay` | 1,500 | 6,293 | 70,921 | 159,969 | 18,634 | 258.1 | `VmHWM` | PASS | 0 |
| Aggressive | python | `cold_isolated` | 500 | 7,353 | 69,173 | 152,345 | 19,268 | 258.1 | `VmHWM` | PASS | 0 |

### Latency by Payload Bucket (`balanced`, `session_replay`)

| Bucket | Count | Blood p50 / p95 / p99 (µs) | Node.js p50 / p95 / p99 (µs) | Python p50 / p95 / p99 (µs) |
| :--- | ---: | ---: | ---: | ---: |
| `10kb-25kb` | 300 | 37 / 69 / 79 | 362 / 1,403 / 1,817 | 992 / 3,601 / 4,028 |
| `25kb-100kb` | 375 | 112 / 214 / 226 | 1,162 / 2,964 / 4,901 | 3,116 / 12,737 / 14,299 |
| `100kb-250kb` | 375 | 280 / 519 / 561 | 3,197 / 10,663 / 18,557 | 10,641 / 33,041 / 35,381 |
| `250kb-500kb` | 225 | 528 / 1,130 / 1,178 | 7,743 / 20,960 / 37,466 | 22,492 / 69,828 / 77,240 |
| `500kb-1mb` | 150 | 1,050 / 2,241 / 2,374 | 13,224 / 66,801 / 75,128 | 37,629 / 147,597 / 156,555 |
| `1mb-2mb` | 75 | 2,033 / 4,127 / 4,150 | 28,642 / 62,113 / 63,146 | 62,226 / 272,335 / 290,674 |

## Benchmark 2 — Prompt-Cache Integrity Audit

### Part A — Deterministic Anthropic 15-Turn `cache_control` Prefix Audit

| Mode | Turns | Restart Turn | Breakpoints Checked | Transfusion Breaks | Naive Stateless Breaks | Cache Hits / Misses | Orig Bytes | Sent Bytes | Reduction | Fail-Open |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Passthrough | 15 | 8 | 37 | **0** | 0 | 0 / 0 | 526.0 KiB | 526.0 KiB | 0.0% | 0 |
| Safe | 15 | 8 | 37 | **0** | 0 | 84 / 13 | 526.0 KiB | 221.7 KiB | 57.8% | 0 |
| Balanced | 15 | 8 | 37 | **0** | 9 | 84 / 13 | 526.0 KiB | 136.9 KiB | 74.0% | 0 |
| Aggressive | 15 | 8 | 37 | **0** | 9 | 84 / 13 | 526.0 KiB | 117.5 KiB | 77.7% | 0 |

### Part B — Live OpenCode / NVIDIA KV Cache Audit

*Not run for this artifact set, so no NVIDIA result is reported. See `bench/README.md` for the reason.*

### Part C — Live Anthropic Prompt-Cache Audit

- **Driver:** `claude`
- **Skipped:** `False`

| Mode | Reqs | API Input | Cache Read | Cache Write | Output | Cache Hit % | Proxy Total | New Stripped | Replayed Stripped | Recorded USD | Fail-Open | HTTP Err |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Passthrough | 30 | 1,417 | 2,835,372 | 33,419 | 4,060 | 98.8% | 56,919 µs (56.92 ms) | 0 B | 0 B | $0.0372 | 0 | 0 |
| Safe | 32 | 1,420 | 2,944,206 | 29,752 | 5,297 | 99.0% | 65,141 µs (65.14 ms) | 24.4 KiB | 476.8 KiB | $0.0382 | 0 | 0 |
| Balanced | 32 | 1,416 | 2,885,098 | 28,357 | 5,278 | 99.0% | 60,044 µs (60.04 ms) | 28.9 KiB | 653.4 KiB | $0.0373 | 0 | 0 |
| Aggressive | 35 | 1,418 | 1,799,199 | 62,641 | 4,768 | 96.6% | 80,325 µs (80.33 ms) | 133.7 KiB | 4.00 MiB | $0.0330 | 0 | 0 |

**Not valid as a savings comparison:** it ran Claude Code with `--tools Read`. That removes ToolSearch, so every request carried all MCP tool schemas, which a normal session defers. The baseline is inflated, and most of what `aggressive` removed was schemas that normal users never send.

| Mode | Cost vs passthrough | Command wall | Wall vs passthrough | Summed request time | Mean TTFT/request | First-turn cache read |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| Passthrough | baseline | 87.2 s | baseline | 40.7 s | 862 ms | 154,678 |
| Safe | not valid | 92.5 s | +6.1% | 46.7 s | 832 ms | 154,673 |
| Balanced | not valid | 92.2 s | +5.7% | 46.7 s | 823 ms | 154,674 |
| Aggressive | not valid | 87.8 s | +0.7% | 41.0 s | 655 ms | 42,517 |

Totals include every recorded proxy request. Command wall includes agent and proxy startup. First-turn cache read shows how warm the provider cache was before a mode started, so unequal values mean the modes did not start from the same cache state.

<details>
<summary>Turn-by-turn live cache telemetry</summary>

| Mode | Turn | Reqs | API Input | Cache Read | Cache Write | Output | Hit % | Proxy µs | Mean TTFT ms | Command wall ms | New Stripped | Recorded USD |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| passthrough | 1 | 3 | 1,335 | 154,678 | 10,224 | 567 | 93.0% | 3,399 | 566 | 6,517 | 0 B | $0.004009 |
| passthrough | 2 | 1 | 4 | 84,499 | 404 | 249 | 99.5% | 2,403 | 997 | 5,387 | 0 B | $0.001051 |
| passthrough | 3 | 2 | 6 | 170,140 | 4,933 | 433 | 97.2% | 3,831 | 620 | 5,768 | 0 B | $0.002905 |
| passthrough | 4 | 2 | 6 | 180,114 | 2,654 | 208 | 98.5% | 4,384 | 568 | 5,189 | 0 B | $0.002437 |
| passthrough | 5 | 2 | 6 | 185,195 | 5,060 | 593 | 97.3% | 4,000 | 705 | 6,902 | 0 B | $0.003161 |
| passthrough | 6 | 2 | 6 | 195,703 | 1,986 | 229 | 99.0% | 3,762 | 612 | 5,294 | 0 B | $0.002469 |
| passthrough | 7 | 2 | 6 | 199,307 | 1,644 | 156 | 99.2% | 3,442 | 928 | 5,397 | 0 B | $0.002400 |
| passthrough | 8 | 2 | 6 | 202,514 | 601 | 332 | 99.7% | 3,713 | 957 | 6,000 | 0 B | $0.002312 |
| passthrough | 9 | 2 | 6 | 203,796 | 443 | 173 | 99.8% | 3,809 | 876 | 5,389 | 0 B | $0.002214 |
| passthrough | 10 | 2 | 6 | 204,632 | 314 | 150 | 99.8% | 3,940 | 961 | 5,691 | 0 B | $0.002185 |
| passthrough | 11 | 2 | 6 | 205,209 | 2,326 | 161 | 98.9% | 5,058 | 1,282 | 6,089 | 0 B | $0.002598 |
| passthrough | 12 | 2 | 6 | 209,895 | 284 | 163 | 99.9% | 3,602 | 1,220 | 5,999 | 0 B | $0.002238 |
| passthrough | 13 | 2 | 6 | 210,461 | 1,823 | 306 | 99.1% | 4,187 | 1,032 | 6,301 | 0 B | $0.002623 |
| passthrough | 14 | 2 | 6 | 214,253 | 407 | 219 | 99.8% | 3,904 | 900 | 5,786 | 0 B | $0.002334 |
| passthrough | 15 | 2 | 6 | 214,976 | 316 | 121 | 99.9% | 3,485 | 932 | 5,488 | 0 B | $0.002274 |
| safe | 1 | 3 | 1,334 | 154,673 | 10,186 | 519 | 93.1% | 3,457 | 835 | 6,951 | 0 B | $0.003977 |
| safe | 2 | 1 | 4 | 84,461 | 388 | 155 | 99.5% | 1,623 | 604 | 4,488 | 0 B | $0.001000 |
| safe | 3 | 2 | 6 | 169,937 | 4,923 | 582 | 97.2% | 4,641 | 668 | 6,389 | 0 B | $0.002976 |
| safe | 4 | 3 | 8 | 270,639 | 3,211 | 579 | 98.8% | 7,254 | 658 | 7,329 | 3.7 KiB | $0.003639 |
| safe | 5 | 3 | 8 | 279,981 | 1,565 | 832 | 99.4% | 7,486 | 645 | 8,293 | 15.7 KiB | $0.003530 |
| safe | 6 | 2 | 6 | 189,458 | 1,743 | 285 | 99.1% | 3,856 | 720 | 5,395 | 0 B | $0.002386 |
| safe | 7 | 2 | 6 | 192,874 | 488 | 179 | 99.7% | 4,217 | 772 | 5,485 | 2.6 KiB | $0.002116 |
| safe | 8 | 2 | 6 | 193,720 | 588 | 486 | 99.7% | 4,465 | 922 | 6,718 | 0 B | $0.002298 |
| safe | 9 | 2 | 6 | 195,142 | 615 | 291 | 99.7% | 3,760 | 988 | 6,190 | 0 B | $0.002221 |
| safe | 10 | 2 | 6 | 196,267 | 641 | 203 | 99.7% | 3,945 | 829 | 5,693 | 2.4 KiB | $0.002193 |
| safe | 11 | 2 | 6 | 197,423 | 2,368 | 264 | 98.8% | 4,313 | 910 | 5,786 | 0 B | $0.002580 |
| safe | 12 | 2 | 6 | 202,253 | 386 | 182 | 99.8% | 3,643 | 924 | 5,492 | 0 B | $0.002191 |
| safe | 13 | 2 | 6 | 202,939 | 1,841 | 373 | 99.1% | 3,859 | 1,008 | 6,598 | 0 B | $0.002585 |
| safe | 14 | 2 | 6 | 206,815 | 473 | 240 | 99.8% | 4,511 | 1,100 | 6,087 | 0 B | $0.002283 |
| safe | 15 | 2 | 6 | 207,624 | 336 | 127 | 99.8% | 4,111 | 967 | 5,588 | 0 B | $0.002208 |
| balanced | 1 | 3 | 1,333 | 154,674 | 7,032 | 553 | 94.9% | 4,123 | 726 | 7,110 | 6.9 KiB | $0.003363 |
| balanced | 2 | 1 | 4 | 81,307 | 442 | 231 | 99.5% | 1,667 | 661 | 4,887 | 0 B | $0.001017 |
| balanced | 3 | 2 | 6 | 163,812 | 5,513 | 700 | 96.7% | 3,651 | 586 | 6,893 | 0 B | $0.003091 |
| balanced | 4 | 3 | 8 | 262,961 | 3,094 | 573 | 98.8% | 5,472 | 867 | 7,887 | 3.7 KiB | $0.003536 |
| balanced | 5 | 3 | 8 | 272,000 | 1,749 | 983 | 99.4% | 6,066 | 616 | 8,906 | 15.7 KiB | $0.003562 |
| balanced | 6 | 2 | 6 | 184,697 | 1,869 | 220 | 99.0% | 3,898 | 606 | 5,186 | 0 B | $0.002331 |
| balanced | 7 | 2 | 6 | 188,173 | 409 | 168 | 99.8% | 3,412 | 688 | 4,994 | 2.6 KiB | $0.002048 |
| balanced | 8 | 2 | 6 | 188,929 | 563 | 470 | 99.7% | 4,288 | 882 | 6,701 | 0 B | $0.002237 |
| balanced | 9 | 2 | 3 | 190,704 | 1,985 | 279 | 99.0% | 3,529 | 902 | 5,987 | 0 B | $0.002444 |
| balanced | 10 | 2 | 6 | 194,150 | 439 | 158 | 99.8% | 3,807 | 954 | 5,290 | 0 B | $0.002109 |
| balanced | 11 | 2 | 6 | 194,858 | 2,310 | 175 | 98.8% | 4,288 | 996 | 5,894 | 0 B | $0.002499 |
| balanced | 12 | 2 | 6 | 199,540 | 296 | 142 | 99.8% | 4,261 | 881 | 5,087 | 0 B | $0.002126 |
| balanced | 13 | 2 | 6 | 200,095 | 2,088 | 299 | 99.0% | 4,213 | 1,040 | 6,103 | 0 B | $0.002569 |
| balanced | 14 | 2 | 6 | 204,315 | 282 | 191 | 99.9% | 3,705 | 1,098 | 5,890 | 0 B | $0.002196 |
| balanced | 15 | 2 | 6 | 204,883 | 286 | 136 | 99.9% | 3,664 | 894 | 5,384 | 0 B | $0.002175 |
| aggressive | 1 | 3 | 1,326 | 42,517 | 43,382 | 568 | 48.7% | 4,350 | 566 | 6,752 | 109.1 KiB | $0.009518 |
| aggressive | 2 | 2 | 6 | 87,257 | 826 | 350 | 99.1% | 4,164 | 610 | 5,889 | 0 B | $0.001213 |
| aggressive | 3 | 3 | 8 | 137,555 | 5,187 | 529 | 96.4% | 6,122 | 559 | 6,603 | 0 B | $0.002678 |
| aggressive | 4 | 3 | 8 | 148,890 | 2,792 | 530 | 98.2% | 6,989 | 585 | 6,901 | 3.7 KiB | $0.002313 |
| aggressive | 5 | 3 | 8 | 157,503 | 1,565 | 814 | 99.0% | 7,192 | 725 | 8,397 | 15.8 KiB | $0.002296 |
| aggressive | 6 | 2 | 6 | 107,985 | 1,841 | 213 | 98.3% | 4,535 | 660 | 5,289 | 0 B | $0.001555 |
| aggressive | 7 | 2 | 6 | 111,419 | 345 | 127 | 99.7% | 4,723 | 718 | 5,195 | 2.7 KiB | $0.001247 |
| aggressive | 8 | 2 | 6 | 112,041 | 528 | 452 | 99.5% | 4,761 | 638 | 6,096 | 0 B | $0.001453 |
| aggressive | 9 | 2 | 6 | 113,361 | 615 | 137 | 99.5% | 6,033 | 714 | 5,089 | 0 B | $0.001326 |
| aggressive | 10 | 2 | 6 | 114,324 | 386 | 142 | 99.7% | 4,728 | 718 | 5,211 | 2.5 KiB | $0.001292 |
| aggressive | 11 | 2 | 6 | 115,095 | 2,331 | 143 | 98.0% | 5,244 | 684 | 4,899 | 0 B | $0.001689 |
| aggressive | 12 | 2 | 6 | 119,759 | 257 | 120 | 99.8% | 5,059 | 666 | 4,887 | 0 B | $0.001310 |
| aggressive | 13 | 3 | 8 | 182,072 | 2,071 | 351 | 98.9% | 6,875 | 671 | 6,296 | 0 B | $0.002411 |
| aggressive | 14 | 2 | 6 | 124,453 | 274 | 153 | 99.8% | 4,671 | 651 | 5,092 | 0 B | $0.001376 |
| aggressive | 15 | 2 | 6 | 124,968 | 241 | 139 | 99.8% | 4,879 | 746 | 5,189 | 0 B | $0.001368 |

</details>

#### Cost recomputed from per-request tokens

Prompts over 100,000 tokens pay the higher rate on every token of that request. Claude Code's own reported cost is an independent check.

| Mode | Requests | Over threshold | Largest prompt | Recorded USD | Without tier | Recomputed USD | Claude Code reported |
|:--|--:|--:|--:|--:|--:|--:|--:|
| passthrough | 30 | 17 | 107,696 | $0.0372 | $0.0372 | $0.1175 | $0.1175 |
| safe | 32 | 9 | 104,029 | $0.0382 | $0.0382 | $0.0813 | $0.0813 |
| balanced | 32 | 6 | 102,634 | $0.0373 | $0.0373 | $0.0651 | $0.0651 |
| aggressive | 35 | 0 | 62,643 | $0.0330 | $0.0330 | $0.0330 | $0.0330 |

#### Recomputed cost by token type

| Mode | Input | Read | Write | Output | Total USD | Writes at 1h |
|:--|--:|--:|--:|--:|--:|--:|
| passthrough | 0.000162 (0.1%) | 0.098974 (84.2%) | 0.013022 (11.1%) | 0.005388 (4.6%) | 0.117546 | 100.0% |
| safe | 0.000152 (0.2%) | 0.066179 (81.4%) | 0.010132 (12.5%) | 0.004873 (6.0%) | 0.081336 | 100.0% |
| balanced | 0.000149 (0.2%) | 0.053223 (81.8%) | 0.007796 (12.0%) | 0.003891 (6.0%) | 0.065059 | 100.0% |
| aggressive | 0.000142 (0.4%) | 0.017992 (54.4%) | 0.012528 (37.9%) | 0.002384 (7.2%) | 0.033046 | 100.0% |

## Benchmark 3 — End-to-End Agent Quality A/B Eval

> **Pricing note:** actual_billed_usd is summed from provider usage priced by the proxy in SQLite (cost_provenance='proxy_priced' when any row > 0, else 'unpriced_or_free_tier'). equiv_sonnet4_usd and equiv_gpt41_usd are synthetic reference estimates at published list rates. · **Cost provenance:** `proxy_priced`

### Per-Mode Summary

| Mode | Pass@1 | Avg Turns | Avg Uncached In | Cache Hit % | Failed Edit Rate | Median TTFT | Avg Wall Time | Proxy p50 / p95 (µs) | Observed final-attempt USD | Equiv. Sonnet 4 USD | Equiv. GPT-4.1 USD |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Passthrough | 91.7% (22/24) | 5.58 | 1,380 | 79.3% | 0.0% (0/37) | 572 ms | 16.1 s | 405 / 1,096 | $0.2458 | $5.4054 | $2.3300 |
| Safe | 95.8% (23/24) | 5.92 | 1,380 | 81.0% | 0.0% (0/37) | 615 ms | 16.4 s | 422 / 1,306 | $0.2475 | $5.4802 | $2.5065 |
| Balanced | 95.8% (23/24) | 6.29 | 1,381 | 82.3% | 0.0% (0/33) | 612 ms | 17.9 s | 533 / 1,175 | $0.2477 | $5.5542 | $2.6805 |
| Aggressive | 91.7% (22/24) | 6.29 | 1,381 | 79.3% | 0.0% (0/32) | 686 ms | 17.8 s | 619 / 1,157 | $0.2369 | $5.2495 | $2.2811 |

### Cost and Time Including Retries

| Mode | All-attempt USD | Cost vs passthrough | Discarded-attempt USD | Retries | Summed task wall | Wall vs passthrough |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| Passthrough | n/a | n/a | n/a | 0 | 388.8 s | baseline |
| Safe | n/a | n/a | n/a | 0 | 396.8 s | +2.0% |
| Balanced | n/a | n/a | n/a | 0 | 433.2 s | +11.4% |
| Aggressive | n/a | n/a | n/a | 0 | 429.4 s | +10.4% |

Retries are discarded transport attempts. Extra agent turns are ordinary requests and are already in the cost. All-attempt USD requires a record of coverage under the rule that checks every inference request. Observed final-attempt USD summarizes the priced usage recorded for evaluated jobs. Summed task wall covers setup, agent, verification, cleanup and backoff for each task. Tasks can overlap, so it is not elapsed suite time.

### Observed Final-Attempt Cost by Token Type

| Mode | Input | Read | Write | Output | Total USD | Writes at 1h |
|:--|--:|--:|--:|--:|--:|--:|
| passthrough | 0.003311 (1.3%) | 0.034785 (14.2%) | 0.174886 (71.2%) | 0.032781 (13.3%) | 0.245763 | 100.0% |
| safe | 0.003312 (1.3%) | 0.038198 (15.4%) | 0.172823 (69.8%) | 0.033147 (13.4%) | 0.247481 | 100.0% |
| balanced | 0.003314 (1.3%) | 0.040407 (16.3%) | 0.166885 (67.4%) | 0.037117 (15.0%) | 0.247723 | 100.0% |
| aggressive | 0.003314 (1.4%) | 0.032948 (13.9%) | 0.165214 (69.7%) | 0.035463 (15.0%) | 0.236939 | 100.0% |

**Price tier:** these costs use the rates for prompts up to 100,000 tokens. Only per-task totals were recorded, but they bound the largest possible prompt at about 75,566 tokens (assuming cached prefixes only grow within a session and one background request per task), so no recomputation was needed. These runs did not restrict `--tools`.

> **Task-level accuracy delta:** `js_07_template_engine` (passed in `safe`, failed in `passthrough`), `js_07_template_engine` (passed in `balanced`, failed in `passthrough`).

### Per-Task Side-by-Side Results

| Task | Lang | Passthrough (Pass / In Tok / Turns / Wall) | Safe (Pass / In Tok / Turns / Wall) | Balanced (Pass / In Tok / Turns / Wall) | Aggressive (Pass / In Tok / Turns / Wall) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `js_01_event_emitter` | `node` | FAIL / 1,385 / 5 / 16.1s | FAIL / 1,391 / 8 / 17.9s | FAIL / 1,389 / 7 / 18.5s | FAIL / 1,393 / 9 / 26.4s |
| `js_02_query_string` | `node` | PASS / 1,395 / 6 / 19.0s | PASS / 1,395 / 6 / 17.3s | PASS / 1,393 / 5 / 20.7s | PASS / 1,393 / 5 / 18.0s |
| `js_03_retry_backoff` | `node` | PASS / 1,364 / 6 / 13.3s | PASS / 1,366 / 7 / 15.5s | PASS / 1,364 / 6 / 17.0s | PASS / 1,364 / 6 / 16.0s |
| `js_04_glob_matcher` | `node` | PASS / 1,351 / 5 / 16.1s | PASS / 1,355 / 7 / 15.5s | PASS / 1,355 / 7 / 19.1s | PASS / 1,353 / 6 / 16.8s |
| `js_05_jwt_claims` | `node` | PASS / 1,386 / 6 / 12.8s | PASS / 1,384 / 5 / 11.8s | PASS / 1,388 / 7 / 15.6s | PASS / 1,384 / 5 / 13.0s |
| `js_06_circuit_breaker` | `node` | PASS / 1,363 / 5 / 13.7s | PASS / 1,363 / 5 / 14.1s | PASS / 1,365 / 6 / 16.7s | PASS / 1,365 / 6 / 15.3s |
| `js_07_template_engine` | `node` | FAIL / 1,368 / 6 / 17.3s | PASS / 1,368 / 6 / 23.0s | PASS / 1,370 / 7 / 28.6s | FAIL / 1,366 / 5 / 13.4s |
| `js_08_task_queue` | `node` | PASS / 1,388 / 7 / 17.1s | PASS / 1,388 / 7 / 15.1s | PASS / 1,388 / 7 / 15.2s | PASS / 1,388 / 7 / 16.5s |
| `js_09_url_normalizer` | `node` | PASS / 1,356 / 6 / 27.4s | PASS / 1,358 / 7 / 21.6s | PASS / 1,356 / 6 / 22.7s | PASS / 1,358 / 7 / 26.9s |
| `js_10_schema_validator` | `node` | PASS / 1,387 / 5 / 12.9s | PASS / 1,387 / 5 / 13.1s | PASS / 1,389 / 6 / 15.8s | PASS / 1,389 / 6 / 15.3s |
| `js_11_cookie_jar` | `node` | PASS / 1,395 / 5 / 14.4s | PASS / 1,397 / 6 / 15.3s | PASS / 1,396 / 6 / 15.7s | PASS / 1,395 / 5 / 14.8s |
| `js_12_state_machine` | `node` | PASS / 1,373 / 5 / 12.2s | PASS / 1,375 / 6 / 13.1s | PASS / 1,375 / 6 / 15.5s | PASS / 1,375 / 6 / 15.4s |
| `py_01_rate_limiter` | `python` | PASS / 1,377 / 5 / 10.0s | PASS / 1,377 / 5 / 11.1s | PASS / 1,377 / 5 / 12.2s | PASS / 1,377 / 5 / 12.7s |
| `py_02_cron_parser` | `python` | PASS / 1,375 / 6 / 23.3s | PASS / 1,375 / 6 / 22.7s | PASS / 1,377 / 7 / 19.7s | PASS / 1,375 / 6 / 21.4s |
| `py_03_lru_ttl_cache` | `python` | PASS / 1,373 / 5 / 10.2s | PASS / 1,371 / 4 / 10.6s | PASS / 1,373 / 5 / 11.2s | PASS / 1,373 / 5 / 11.3s |
| `py_04_csv_dialect` | `python` | PASS / 1,360 / 6 / 18.1s | PASS / 1,358 / 5 / 18.9s | PASS / 1,360 / 6 / 17.1s | PASS / 1,360 / 6 / 16.7s |
| `py_05_semver_ranges` | `python` | PASS / 1,461 / 5 / 23.6s | PASS / 1,459 / 4 / 17.2s | PASS / 1,463 / 6 / 19.8s | PASS / 1,463 / 6 / 20.5s |
| `py_06_json_patch` | `python` | PASS / 1,396 / 5 / 16.1s | PASS / 1,398 / 6 / 16.2s | PASS / 1,396 / 5 / 15.9s | PASS / 1,396 / 5 / 15.7s |
| `py_07_dag_scheduler` | `python` | PASS / 1,365 / 7 / 16.7s | PASS / 1,365 / 7 / 17.9s | PASS / 1,363 / 6 / 15.5s | PASS / 1,367 / 8 / 19.3s |
| `py_08_markdown_toc` | `python` | PASS / 1,364 / 5 / 15.4s | PASS / 1,370 / 8 / 21.1s | PASS / 1,368 / 7 / 19.0s | PASS / 1,368 / 7 / 18.9s |
| `py_09_http_router` | `python` | PASS / 1,344 / 5 / 13.5s | PASS / 1,344 / 5 / 16.1s | PASS / 1,346 / 6 / 17.1s | PASS / 1,348 / 7 / 18.5s |
| `py_10_ini_interpolator` | `python` | PASS / 1,351 / 5 / 14.0s | PASS / 1,353 / 6 / 13.2s | PASS / 1,357 / 8 / 18.0s | PASS / 1,357 / 8 / 19.0s |
| `py_11_log_aggregator` | `python` | PASS / 1,447 / 6 / 13.3s | PASS / 1,447 / 6 / 16.0s | PASS / 1,447 / 6 / 14.8s | PASS / 1,453 / 9 / 24.5s |
| `py_12_diff_apply` | `python` | PASS / 1,385 / 7 / 19.5s | PASS / 1,381 / 5 / 19.7s | PASS / 1,387 / 8 / 28.8s | PASS / 1,383 / 6 / 20.0s |

## Per-Pass Savings Attribution

| Dataset | Mode | Logs | Dedup/Diff | Junk Guard | Query Slicer | Tool Minifier | System | Total New Stripped |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Bench 1 (corpus) | Safe | 41.61 MiB | 8.81 MiB | 23.79 MiB | 0 B | 0 B | 0 B | 74.20 MiB |
| Bench 1 (corpus) | Balanced | 41.61 MiB | 8.81 MiB | 23.79 MiB | 21.45 MiB | 0 B | 0 B | 95.66 MiB |
| Bench 1 (corpus) | Aggressive | 41.61 MiB | 8.81 MiB | 23.79 MiB | 21.45 MiB | 692.9 KiB | 0 B | 96.33 MiB |
| Bench 2C (Anthropic live) | Safe | 0 B | 5.0 KiB | 19.4 KiB | 0 B | 0 B | 0 B | 24.4 KiB |
| Bench 2C (Anthropic live) | Balanced | 0 B | 2.6 KiB | 19.4 KiB | 6.9 KiB | 0 B | 0 B | 28.9 KiB |
| Bench 2C (Anthropic live) | Aggressive | 0 B | 5.2 KiB | 19.5 KiB | 6.9 KiB | 102.2 KiB | 0 B | 133.7 KiB |
| Bench 3 (agent eval) | Safe | 21.8 KiB | 0 B | 0 B | 0 B | 0 B | 0 B | 21.8 KiB |
| Bench 3 (agent eval) | Balanced | 26.8 KiB | 0 B | 0 B | 168.9 KiB | 0 B | 0 B | 195.7 KiB |
| Bench 3 (agent eval) | Aggressive | 16.8 KiB | 0 B | 0 B | 118.5 KiB | 393.7 KiB | 0 B | 529.0 KiB |

## Benchmark 4 — Growing Sessions: Cold vs. Warm Turns

Agents resend the whole conversation every turn. The proxy keeps the previous request of each session in memory and only scans and compresses what is new. Each session here starts at the listed size and grows by 2–14 KiB on each of 40 turns, in `balanced` mode. **Before** and **after** are the proxy without and with this change, and both sent byte-identical requests.

> [!IMPORTANT]
> **Warm numbers are not overall numbers.** They only describe later turns of a session that is still in memory. The first turn costs the cold time. A session dropped from memory falls back to the before time, and rewritten history can cost up to the cold time. For mixed payloads, use Benchmark 1.

![Growing sessions](charts/growth_cold_warm.svg)

### Cold turns (empty caches)

| Session size | Samples | Before p50 / p95 / p99 (µs) | After p50 / p95 / p99 (µs) | p50 change | p95 change |
| :--- | ---: | ---: | ---: | ---: | ---: |
| `100KiB` | 41 | 639 / 1,184 / 1,194 | 646 / 1,180 / 1,205 | +1.1% | -0.3% |
| `250KiB` | 41 | 1,216 / 1,547 / 1,607 | 1,232 / 1,567 / 1,607 | +1.3% | +1.3% |
| `500KiB` | 41 | 2,283 / 2,872 / 3,234 | 2,311 / 2,875 / 2,914 | +1.2% | +0.1% |
| `1MiB` | 41 | 4,292 / 5,047 / 5,057 | 4,327 / 5,061 / 5,098 | +0.8% | +0.3% |
| `2MiB` | 41 | 9,891 / 10,486 / 10,658 | 9,612 / 10,358 / 10,370 | -2.8% | -1.2% |

### Warm turns (session already in memory)

| Session size | Samples | Before p50 / p95 / p99 (µs) | After p50 / p95 / p99 (µs) | p50 change | p95 change |
| :--- | ---: | ---: | ---: | ---: | ---: |
| `100KiB` | 200 | 243 / 384 / 388 | 64 / 95 / 133 | -73.7% | -75.3% |
| `250KiB` | 200 | 359 / 464 / 477 | 66 / 111 / 124 | -81.6% | -76.1% |
| `500KiB` | 200 | 608 / 738 / 750 | 83 / 138 / 236 | -86.3% | -81.3% |
| `1MiB` | 200 | 1,051 / 1,188 / 1,198 | 107 / 208 / 233 | -89.8% | -82.5% |
| `2MiB` | 200 | 2,070 / 2,206 / 2,286 | 164 / 321 / 342 | -92.1% | -85.4% |

Recorded with governor `performance` and a 1-minute load average of 1.31–1.37 on a machine that was otherwise idle.

### Memory and latency with concurrent ~2 MiB sessions

The real proxy, with every session sending its turns at the same moment. Values are the median of 5 runs, with the range in brackets. Latency is the proxy's own time per request, including contention between sessions, so it is higher than in the tables above.

| Sessions | Store | Build | RSS after run (MiB) | Peak RSS (MiB) | Cold p50 (µs) | Warm p50 (µs) | Warm p95 (µs) |
| ---: | :--- | :--- | ---: | ---: | ---: | ---: | ---: |
| 8 | memory only | before | 142 [139–142] | 207 [204–210] | 12,211 [11,172–13,017] | 2,924 [2,705–3,423] | 4,087 [3,382–4,478] |
| 8 | memory only | after | 171 [165–173] | 230 [229–233] | 12,871 [12,443–14,345] | 1,600 [1,410–1,795] | 2,201 [2,084–2,656] |
| 8 | SQLite | before | 253 [251–254] | 253 [251–254] | 12,614 [11,866–13,452] | 2,935 [2,845–3,433] | 4,082 [3,950–4,743] |
| 8 | SQLite | after | 290 [286–293] | 290 [286–293] | 15,285 [14,605–16,642] | 1,696 [1,477–1,825] | 2,465 [2,168–2,940] |
| 16 | memory only | before | 100 [98–100] | 235 [233–235] | 15,099 [14,427–17,781] | 3,850 [3,615–4,091] | 5,611 [5,279–6,186] |
| 16 | memory only | after | 159 [147–176] | 292 [287–306] | 19,560 [18,757–22,980] | 3,412 [3,328–3,589] | 7,263 [6,804–9,142] |
| 16 | SQLite | before | 307 [304–307] | 307 [304–307] | 18,225 [17,986–18,924] | 3,965 [3,841–4,313] | 5,580 [5,412–6,573] |
| 16 | SQLite | after | 386 [384–396] | 386 [384–396] | 27,298 [26,668–30,541] | 3,678 [3,349–3,829] | 7,903 [7,187–10,270] |

This benchmark used the earlier 48 MiB checkpoint cap and 16 slots. The current cap is 96 MiB across 16 slots. When the active sessions do not fit, the oldest is dropped and its next turn takes the full path and stores the session again.

**Slower than before in these runs:** warm p95 with 16 sessions, memory only (+29.4%) · warm p95 with 16 sessions, SQLite (+41.6%) · cold p50 with 8 sessions, memory only (+5.4%) · cold p50 with 8 sessions, SQLite (+21.2%) · cold p50 with 16 sessions, memory only (+29.5%) · cold p50 with 16 sessions, SQLite (+49.8%).

## Honest Limitations & Methodology Notes

1. **Microbenchmark power-state metadata:** `bench1_microbench.json` records OS/kernel/CPU/RAM and binary sizes; if `power_profile` / `cpu_governor` / frequency fields are absent from `metadata`, absolute µs numbers should not be assumed to reflect peak boosted AC clocks.
2. **Proxy pricing and alternative models:** Benchmark 3 uses `cost_provenance = proxy_priced`. Synthetic `equiv_sonnet4_usd` and `equiv_gpt41_usd` values are computed solely from published list rates to allow apples-to-apples comparison across token shapes.
3. **Usage-priced, not invoiced:** Live costs apply the local price table in `src/metrics/pricing.blood` to provider-reported input, cache-read, cache-write and output tokens. Provider invoices may differ. In the Benchmark 3 token-type table, cache-write cost is the recorded total minus the other three categories, checked against the 5-minute and 1-hour write rates.
4. **Small samples:** Each live result is one run per mode, or one per task and mode. Agents choose different paths between runs, and turn count and output length move cost and time independently of compression. Small differences are not evidence of savings, speedup or an accuracy change.
5. **Provider cache state:** Audit modes run one after another. Runs without priming do not control how warm each mode starts. First-turn cache reads were `passthrough` 154,678 · `safe` 154,673 · `balanced` 154,674 · `aggressive` 42,517 tokens. A mode that starts colder pays more for cache writes, and one that starts warmer pays less.
6. **TTFT definition:** TTFT is the time to the first upstream response body chunk. That chunk can arrive before any generated text, so it is not time to first visible token.
7. **Stripped bytes are not billed tokens:** Pass attribution counts bytes removed from requests. This report does not convert them, including tool-schema bytes, into token or dollar savings.
8. **Tested build:** The artifacts do not record a source commit. `bench/README.md` names the build used for the live runs.
9. **Provider caching semantics differ:** No live OpenAI-compatible provider was measured in this artifact set; deterministic Anthropic `cache_control` breakpoint invariance is audited separately in Benchmark 2A (`0` prefix breaks and `0` fail-open events across 4 modes). Live Anthropic `cache_read_input_tokens` and `cache_creation_input_tokens` are captured separately in Benchmark 2C (`bench2_cache_audit_anthropic.json`).
10. **Benchmark 3 task catalog disclosure:** Benchmark 3 tasks use prompted bugfix descriptions with generated contextual helper functions (measuring prompted multi-file repair under realistic dedup/slicing context, not open-ended bug discovery).
11. **Binary/runtime footprint symmetry:** Node.js counts runtime + reference script; Python counts the `python3` binary stub + reference script (excluding `libpython` and stdlib).
12. **Parity guarantee:** Benchmark 1 compares identical pass outputs across Blood, Node.js, and Python (`deterministic` and `fail_open_count` reported above).

## Re-run Commands

```bash
# 1. Build release binary
blood build --release -o ./transfusion

# 2. Benchmark 1 — microbenchmark (Blood vs Node.js vs Python)
python3 bench/run_microbench.py \
  --out-json bench/results/bench1_microbench.json \
  --out-buckets-csv bench/results/bench1_latency_by_bucket.csv \
  --out-attribution-csv bench/results/bench1_pass_attribution.csv

# 3. Benchmark 2 — Deterministic prefix audit (offline) or live audit
python3 bench/run_cache_audit.py --skip-live
# Optional live NVIDIA audit (overwrites the offline-only files above):
python3 bench/run_cache_audit.py --driver opencode-nvidia --include-aggressive
# Live Anthropic audit (isolated dir so bench2_cache_audit.json is not overwritten):
python3 bench/run_cache_audit.py --driver claude --include-aggressive --results-dir /tmp/tf_anthropic_audit
cp /tmp/tf_anthropic_audit/bench2_cache_audit.json bench/results/bench2_cache_audit_anthropic.json
cp /tmp/tf_anthropic_audit/bench2_cache_turns.csv bench/results/bench2_cache_turns_anthropic.csv
cp /tmp/tf_anthropic_audit/bench2_cache_requests.json bench/results/bench2_cache_requests_anthropic.json

# 4. Benchmark 3 — A/B coding agent eval
python3 bench/run_agent_eval.py --driver claude --modes passthrough,safe,balanced,aggressive --concurrency 3

# Cost by token type for both live Anthropic benchmarks
python3 bench/bill_breakdown.py --turns bench/results/bench2_cache_turns_anthropic.csv --requests bench/results/bench2_cache_requests_anthropic.json --eval bench/results/bench3_agent_eval.csv

# 5. Benchmark 4 — growing sessions, cold vs. warm (--baseline-bin is an older release build)
python3 bench/run_growth_bench.py --baseline-bin /tmp/transfusion-before --out-json bench/results/bench4_growth.json
python3 bench/run_session_rss.py --baseline-bin /tmp/transfusion-before --out-json bench/results/bench4_session_rss.json

# 6. Regenerate SVG charts & this Markdown report
python3 bench/render_charts.py --results-dir bench/results --out-dir bench/charts
python3 bench/generate_report.py --results-dir bench/results --out bench/RESULTS.md --charts-dir bench/charts

# 7. Replay your own recorded session DB locally
./transfusion bench replay --from-db ~/.transfusion/transfusion.sqlite --mode balanced
```
