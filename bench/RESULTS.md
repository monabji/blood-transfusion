# TRANSFUSION — Phase 5 Benchmark Report

> **Generated:** 2026-12-27 UTC · **Generator:** `bench/generate_report.py` (100% computed from raw JSON/CSV artifacts, zero hardcoded numbers)

## TL;DR Executive Summary

| Metric | Value | Source |
| :--- | :--- | :--- |
| Corpus size reduction (`safe` / `balanced`) | **64.2%** / **73.5%** | Benchmark 1 (`500` payloads, `1,500` samples) |
| Blood overall latency (`balanced`, `session_replay`) | p50 **918 µs** · p95 **9,165 µs (9.16 ms)** (6.1× faster than Node.js, 15.8× faster than Python) | Benchmark 1 |
| Blood `< 1 ms` p95 bucket check (`balanced`) | `10 KiB-25 KiB`: **271 µs** (< 1 ms) · `25 KiB-100 KiB`: **898 µs** (< 1 ms) · `100 KiB-250 KiB`: **2,413 µs (2.41 ms)** (exceeds 1 ms) | Benchmark 1 |
| Deterministic 15-turn Anthropic prefix breaks (`balanced`) | **0** Transfusion vs **9** Naive Stateless (37 breakpoints checked, restart @ T8) | Benchmark 2A |
| Live prompt-cache hit rate (`balanced`, `opencode-nvidia`) | **94.4%** | Benchmark 2B |
| Live Anthropic prompt-cache (`balanced`, `claude`) | **99.0%** hit rate · **-22.3%** cache writes · **-6.2%** billed USD (`$0.0381` → `$0.0358`) | Benchmark 2C |
| Agent Pass@1 (`passthrough` → `balanced`) | **95.8%** (23/24) → **91.7%** (22/24) | Benchmark 3 |
| Cost (`balanced`) | **$0.2459** billed · **$5.4733** Sonnet 4 equiv. | Benchmark 3 |

![Latency Comparison](charts/latency_comparison.svg)
![Cache Integrity](charts/cache_integrity.svg)
![Agent A/B Eval](charts/agent_ab_eval.svg)
![Per-Pass Attribution](charts/pass_attribution.svg)

## Environment & Reproducibility

| Property | Value |
| :--- | :--- |
| OS / Kernel / Arch | `Linux` / `7.2.15-1-omarchy` / `x86_64` |
| CPU | `AMD Ryzen 9 9955HX 16-Core Processor` (32 logical cores) |
| Total RAM | 30.60 GiB |
| Power state / Governor | not recorded in `bench1_microbench.json` metadata |
| Blood binary | `transfusion 0.1.0 (blood)` (8.16 MiB) |
| Node.js runtime + ref | `v26.12.0` (62.86 MiB (62.72 MiB runtime + 141.5 KiB ref)) |
| Python stub + ref | `Python 3.14.8` (71.9 KiB (14.1 KiB stub + 57.8 KiB ref; excludes libpython/stdlib)) |
| Corpus | `bench/data/corpus_500.jsonl` (payloads=500, warmup=1, iters=3, session_replay samples=1,500) |

## Benchmark 1 — Microbenchmark (Blood vs. Node.js vs. Python)

### Overall Summary (`session_replay` and `cold_isolated`)

| Mode | Engine | Scope | Samples | p50 (µs) | p95 (µs) | p99 (µs) | Mean (µs) | Peak RSS (MiB) | RSS Source | Determinism | Fail-Open |
| :--- | :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | :--- | :--- | ---: |
| Safe | blood | `session_replay` | 1,500 | 880 | 6,900 | 14,047 | 1,805 | 279.1 | `VmHWM` | PASS | 0 |
| Safe | blood | `cold_isolated` | 500 | 959 | 7,998 | 14,018 | 1,956 | 279.1 | `VmHWM` | PASS | 0 |
| Safe | node | `session_replay` | 1,500 | 1,998 | 43,411 | 104,696 | 8,928 | 1,048.7 | `VmHWM` | PASS | 0 |
| Safe | node | `cold_isolated` | 500 | 2,122 | 42,503 | 99,967 | 9,021 | 1,048.7 | `VmHWM` | PASS | 0 |
| Safe | python | `session_replay` | 1,500 | 9,208 | 98,421 | 203,177 | 22,163 | 255.6 | `VmHWM` | PASS | 0 |
| Safe | python | `cold_isolated` | 500 | 11,759 | 101,400 | 187,153 | 23,817 | 255.6 | `VmHWM` | PASS | 0 |
| Balanced | blood | `session_replay` | 1,500 | 918 | 9,165 | 17,176 | 2,115 | 277.8 | `VmHWM` | PASS | 0 |
| Balanced | blood | `cold_isolated` | 500 | 973 | 9,334 | 17,094 | 2,270 | 277.8 | `VmHWM` | PASS | 0 |
| Balanced | node | `session_replay` | 1,500 | 3,194 | 56,233 | 112,005 | 11,766 | 1,101.4 | `VmHWM` | PASS | 0 |
| Balanced | node | `cold_isolated` | 500 | 3,313 | 58,070 | 113,805 | 11,827 | 1,101.4 | `VmHWM` | PASS | 0 |
| Balanced | python | `session_replay` | 1,500 | 12,912 | 144,603 | 318,581 | 37,518 | 271.0 | `VmHWM` | PASS | 0 |
| Balanced | python | `cold_isolated` | 500 | 14,170 | 147,103 | 323,455 | 39,667 | 271.0 | `VmHWM` | PASS | 0 |
| Aggressive | blood | `session_replay` | 1,500 | 927 | 9,203 | 17,777 | 2,159 | 274.4 | `VmHWM` | PASS | 0 |
| Aggressive | blood | `cold_isolated` | 500 | 1,031 | 9,734 | 18,269 | 2,373 | 274.4 | `VmHWM` | PASS | 0 |
| Aggressive | node | `session_replay` | 1,500 | 3,496 | 58,347 | 119,921 | 12,204 | 1,177.5 | `VmHWM` | PASS | 0 |
| Aggressive | node | `cold_isolated` | 500 | 3,610 | 59,319 | 112,646 | 12,190 | 1,177.5 | `VmHWM` | PASS | 0 |
| Aggressive | python | `session_replay` | 1,500 | 12,358 | 145,827 | 320,186 | 36,844 | 269.8 | `VmHWM` | PASS | 0 |
| Aggressive | python | `cold_isolated` | 500 | 14,159 | 145,186 | 319,677 | 38,482 | 269.8 | `VmHWM` | PASS | 0 |

> **Honest `< 1 ms` disclosure (`balanced`, `session_replay`):** `10kb-25kb`: **271 µs** (< 1 ms) · `25kb-100kb`: **898 µs** (< 1 ms) · `100kb-250kb`: **2,413 µs (2.41 ms)** (exceeds 1 ms). On `100kb-250kb`, Blood is still 8.7× faster than Node.js, 29.3× faster than Python. Check CPU power/governor state before comparing across hardware.

### Latency by Payload Bucket (`balanced`, `session_replay`)

| Bucket | Count | Blood p50 / p95 / p99 (µs) | Node.js p50 / p95 / p99 (µs) | Python p50 / p95 / p99 (µs) |
| :--- | ---: | ---: | ---: | ---: |
| `10kb-25kb` | 300 | 143 / 271 / 296 | 609 / 2,627 / 3,540 | 1,963 / 7,768 / 8,199 |
| `25kb-100kb` | 375 | 483 / 898 / 936 | 1,999 / 5,321 / 10,072 | 6,396 / 27,269 / 29,488 |
| `100kb-250kb` | 375 | 1,470 / 2,413 / 3,269 | 5,615 / 21,034 / 36,978 | 21,518 / 70,610 / 74,163 |
| `250kb-500kb` | 225 | 3,181 / 5,092 / 6,759 | 13,838 / 44,726 / 76,959 | 45,348 / 147,061 / 164,845 |
| `500kb-1mb` | 150 | 5,614 / 10,511 / 12,498 | 25,517 / 131,144 / 144,839 | 75,712 / 314,157 / 322,744 |
| `1mb-2mb` | 75 | 10,068 / 19,859 / 20,141 | 56,191 / 109,179 / 109,293 | 129,979 / 593,728 / 623,988 |

## Benchmark 2 — Prompt-Cache Integrity Audit

### Part A — Deterministic Anthropic 15-Turn `cache_control` Prefix Audit

| Mode | Turns | Restart Turn | Breakpoints Checked | Transfusion Breaks | Naive Stateless Breaks | Cache Hits / Misses | Orig Bytes | Sent Bytes | Reduction | Fail-Open |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Passthrough | 15 | 8 | 37 | **0** | 0 | 0 / 0 | 526.0 KiB | 526.0 KiB | 0.0% | 0 |
| Safe | 15 | 8 | 37 | **0** | 0 | 84 / 13 | 526.0 KiB | 221.7 KiB | 57.8% | 0 |
| Balanced | 15 | 8 | 37 | **0** | 9 | 84 / 13 | 526.0 KiB | 172.7 KiB | 67.2% | 0 |
| Aggressive | 15 | 8 | 37 | **0** | 9 | 84 / 13 | 526.0 KiB | 157.9 KiB | 70.0% | 0 |

### Part B — Live Server-Side KV Cache Audit (`opencode-nvidia`)

- **Driver:** `opencode-nvidia`
- **Skipped:** `False`

| Mode | Reqs | API Input | Cache Read | Cache Write | Output | Cache Hit % | Proxy Total | New Stripped | Replayed Stripped | Provider-reported USD | Fail-Open | HTTP Err |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Passthrough | 37 | 165,471 | 2,147,904 | 0 | 38,051 | 92.8% | 198,263 µs (198.26 ms) | 0 B | 0 B | $0.0000 | 0 | 0 |
| Safe | 32 | 89,237 | 1,017,984 | 0 | 8,522 | 91.9% | 66,914 µs (66.91 ms) | 14.6 KiB | 304.6 KiB | $0.0000 | 0 | 0 |
| Balanced | 37 | 78,905 | 1,334,784 | 0 | 12,483 | 94.4% | 88,941 µs (88.94 ms) | 24.5 KiB | 597.5 KiB | $0.0000 | 0 | 0 |

> *Note: `$0.0000` reflects unpriced/free-tier `opencode-nvidia` runs (not verified zero-cost invoices); contrast with `proxy_priced` Anthropic billing in Part C.*

<details>
<summary>Turn-by-turn live cache telemetry</summary>

| Mode | Turn | Reqs | API Input | Cache Read | Output | Hit % | Proxy µs | TTFT ms | New Stripped |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| passthrough | 1 | 9 | 41,217 | 192,192 | 23,354 | 82.3% | 106,035 | 12,164 | 0 B |
| passthrough | 2 | 1 | 6,375 | 48,576 | 250 | 88.4% | 2,007 | 5,742 | 0 B |
| passthrough | 3 | 2 | 4,457 | 109,824 | 1,416 | 96.1% | 8,740 | 17,180 | 0 B |
| passthrough | 4 | 2 | 4,467 | 118,272 | 338 | 96.4% | 4,426 | 4,055 | 0 B |
| passthrough | 5 | 2 | 72,179 | 61,248 | 4,281 | 45.9% | 18,033 | 27,342 | 0 B |
| passthrough | 6 | 2 | 3,895 | 139,392 | 356 | 97.3% | 4,131 | 2,430 | 0 B |
| passthrough | 7 | 2 | 3,796 | 143,616 | 907 | 97.4% | 6,899 | 1,929 | 0 B |
| passthrough | 8 | 2 | 2,577 | 147,840 | 1,289 | 98.3% | 6,878 | 2,681 | 0 B |
| passthrough | 9 | 2 | 3,615 | 149,952 | 443 | 97.6% | 4,194 | 2,642 | 0 B |
| passthrough | 10 | 2 | 2,773 | 152,064 | 391 | 98.2% | 4,416 | 2,394 | 0 B |
| passthrough | 11 | 2 | 5,488 | 152,064 | 496 | 96.5% | 4,584 | 3,777 | 0 B |
| passthrough | 12 | 2 | 4,036 | 156,288 | 430 | 97.5% | 4,258 | 2,567 | 0 B |
| passthrough | 13 | 3 | 6,040 | 240,768 | 2,563 | 97.6% | 13,052 | 5,614 | 0 B |
| passthrough | 14 | 2 | 2,205 | 166,848 | 1,031 | 98.7% | 5,743 | 2,256 | 0 B |
| passthrough | 15 | 2 | 2,351 | 168,960 | 506 | 98.6% | 4,867 | 2,593 | 0 B |
| safe | 1 | 3 | 23,580 | 14,784 | 1,260 | 38.5% | 6,781 | 2,491 | 0 B |
| safe | 2 | 1 | 1,140 | 21,120 | 117 | 94.9% | 1,066 | 2,479 | 0 B |
| safe | 3 | 2 | 27,277 | 21,120 | 1,386 | 43.6% | 6,802 | 2,413 | 0 B |
| safe | 4 | 3 | 6,807 | 78,144 | 417 | 92.0% | 4,360 | 2,358 | 3.9 KiB |
| safe | 5 | 3 | 7,534 | 88,704 | 1,846 | 92.2% | 10,514 | 5,299 | 7.9 KiB |
| safe | 6 | 2 | 1,720 | 71,808 | 306 | 97.7% | 3,022 | 3,889 | 0 B |
| safe | 7 | 2 | 3,918 | 71,808 | 191 | 94.8% | 3,762 | 1,764 | 2.8 KiB |
| safe | 8 | 2 | 799 | 76,032 | 855 | 99.0% | 6,038 | 1,738 | 0 B |
| safe | 9 | 2 | 3,004 | 76,032 | 256 | 96.2% | 2,702 | 2,195 | 0 B |
| safe | 10 | 2 | 3,914 | 76,032 | 215 | 95.1% | 3,361 | 2,355 | 0 B |
| safe | 11 | 2 | 1,984 | 80,256 | 192 | 97.6% | 3,053 | 13,380 | 0 B |
| safe | 12 | 2 | 2,127 | 82,368 | 239 | 97.5% | 3,123 | 5,580 | 0 B |
| safe | 13 | 2 | 1,939 | 84,480 | 734 | 97.8% | 5,008 | 2,697 | 0 B |
| safe | 14 | 2 | 2,378 | 86,592 | 300 | 97.3% | 3,663 | 4,716 | 0 B |
| safe | 15 | 2 | 1,116 | 88,704 | 208 | 98.8% | 3,659 | 3,089 | 0 B |
| balanced | 1 | 8 | 28,792 | 139,392 | 2,320 | 82.9% | 13,628 | 27,700 | 12.4 KiB |
| balanced | 2 | 1 | 1,384 | 27,456 | 138 | 95.2% | 1,337 | 960 | 0 B |
| balanced | 3 | 2 | 6,614 | 54,912 | 1,600 | 89.3% | 8,844 | 2,702 | 0 B |
| balanced | 4 | 3 | 3,929 | 101,376 | 362 | 96.3% | 5,193 | 7,164 | 3.9 KiB |
| balanced | 5 | 3 | 6,437 | 109,824 | 3,156 | 94.5% | 15,474 | 3,395 | 0 B |
| balanced | 6 | 2 | 2,469 | 82,368 | 363 | 97.1% | 4,579 | 1,925 | 2.8 KiB |
| balanced | 7 | 2 | 1,845 | 84,480 | 800 | 97.9% | 4,035 | 2,705 | 2.8 KiB |
| balanced | 8 | 2 | 3,481 | 84,480 | 813 | 96.0% | 4,628 | 2,928 | 0 B |
| balanced | 9 | 2 | 3,583 | 86,592 | 457 | 96.0% | 4,772 | 52,248 | 0 B |
| balanced | 10 | 2 | 2,857 | 88,704 | 223 | 96.9% | 3,507 | 2,412 | 2.6 KiB |
| balanced | 11 | 2 | 5,239 | 88,704 | 225 | 94.4% | 3,309 | 14,633 | 0 B |
| balanced | 12 | 2 | 3,481 | 92,928 | 378 | 96.4% | 3,847 | 2,262 | 0 B |
| balanced | 13 | 2 | 3,380 | 95,040 | 858 | 96.6% | 6,222 | 8,849 | 0 B |
| balanced | 14 | 2 | 4,151 | 97,152 | 544 | 95.9% | 6,011 | 13,328 | 0 B |
| balanced | 15 | 2 | 1,263 | 101,376 | 246 | 98.8% | 3,555 | 3,809 | 0 B |

</details>

### Part C — Live Anthropic Prompt-Cache Audit

- **Driver:** `claude`
- **Skipped:** `False`

| Mode | Reqs | API Input | Cache Read | Cache Write | Output | Cache Hit % | Proxy Total | New Stripped | Replayed Stripped | Actual Billed USD | Fail-Open | HTTP Err |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Passthrough | 29 | 83 | 2,869,236 | 35,408 | 4,730 | 98.8% | 64,731 µs (64.73 ms) | 0 B | 0 B | $0.0381 | 0 | 0 |
| Safe | 32 | 92 | 3,138,918 | 34,976 | 5,736 | 98.9% | 73,533 µs (73.53 ms) | 24.4 KiB | 496.2 KiB | $0.0413 | 0 | 0 |
| Balanced | 30 | 88 | 2,792,534 | 27,511 | 4,705 | 99.0% | 64,708 µs (64.71 ms) | 20.8 KiB | 426.8 KiB | $0.0358 | 0 | 0 |

<details>
<summary>Turn-by-turn live cache telemetry</summary>

| Mode | Turn | Reqs | API Input | Cache Read | Output | Hit % | Proxy µs | TTFT ms | New Stripped |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| passthrough | 1 | 2 | 4 | 154,688 | 591 | 93.8% | 3,839 | 2,217 | 0 B |
| passthrough | 2 | 1 | 4 | 84,517 | 343 | 99.5% | 1,946 | 1,020 | 0 B |
| passthrough | 3 | 2 | 6 | 170,323 | 523 | 97.1% | 3,906 | 2,810 | 0 B |
| passthrough | 4 | 2 | 6 | 180,559 | 351 | 98.5% | 3,914 | 2,034 | 0 B |
| passthrough | 5 | 2 | 6 | 185,857 | 524 | 97.3% | 4,272 | 2,410 | 0 B |
| passthrough | 6 | 2 | 6 | 196,376 | 217 | 99.0% | 5,082 | 3,404 | 0 B |
| passthrough | 7 | 2 | 3 | 200,272 | 255 | 98.5% | 4,901 | 3,048 | 0 B |
| passthrough | 8 | 2 | 6 | 205,858 | 523 | 99.7% | 5,701 | 3,240 | 0 B |
| passthrough | 9 | 2 | 6 | 207,442 | 239 | 99.7% | 4,103 | 2,931 | 0 B |
| passthrough | 10 | 2 | 6 | 208,536 | 167 | 99.8% | 4,476 | 3,041 | 0 B |
| passthrough | 11 | 2 | 6 | 209,190 | 179 | 98.9% | 4,231 | 3,216 | 0 B |
| passthrough | 12 | 2 | 6 | 213,905 | 162 | 99.9% | 4,147 | 2,717 | 0 B |
| passthrough | 13 | 2 | 6 | 214,482 | 300 | 99.2% | 5,215 | 2,834 | 0 B |
| passthrough | 14 | 2 | 6 | 218,261 | 217 | 99.8% | 4,916 | 2,958 | 0 B |
| passthrough | 15 | 2 | 6 | 218,970 | 139 | 99.9% | 4,082 | 3,327 | 0 B |
| safe | 1 | 2 | 4 | 154,685 | 495 | 93.9% | 4,630 | 2,056 | 0 B |
| safe | 2 | 1 | 4 | 84,413 | 322 | 99.5% | 1,934 | 1,356 | 0 B |
| safe | 3 | 2 | 6 | 170,107 | 504 | 97.0% | 3,704 | 1,990 | 0 B |
| safe | 4 | 3 | 8 | 271,098 | 536 | 98.9% | 5,730 | 3,280 | 3.7 KiB |
| safe | 5 | 4 | 10 | 374,482 | 879 | 98.4% | 8,459 | 4,802 | 15.7 KiB |
| safe | 6 | 2 | 6 | 199,074 | 231 | 99.1% | 4,877 | 2,635 | 0 B |
| safe | 7 | 2 | 6 | 202,546 | 325 | 99.8% | 4,727 | 2,491 | 2.6 KiB |
| safe | 8 | 2 | 6 | 203,463 | 491 | 99.6% | 5,095 | 2,334 | 0 B |
| safe | 9 | 2 | 6 | 205,046 | 213 | 99.7% | 5,026 | 2,890 | 0 B |
| safe | 10 | 2 | 6 | 206,105 | 343 | 99.7% | 4,498 | 3,138 | 2.4 KiB |
| safe | 11 | 2 | 6 | 207,346 | 261 | 98.8% | 4,510 | 2,905 | 0 B |
| safe | 12 | 2 | 6 | 212,292 | 341 | 99.8% | 5,590 | 2,827 | 0 B |
| safe | 13 | 2 | 6 | 213,132 | 341 | 99.1% | 4,704 | 2,774 | 0 B |
| safe | 14 | 2 | 6 | 217,133 | 328 | 99.8% | 4,789 | 3,241 | 0 B |
| safe | 15 | 2 | 6 | 217,996 | 126 | 99.8% | 5,260 | 2,625 | 0 B |
| balanced | 1 | 2 | 4 | 154,688 | 527 | 94.9% | 4,682 | 2,293 | 4.2 KiB |
| balanced | 2 | 1 | 4 | 82,632 | 186 | 99.4% | 1,793 | 1,027 | 0 B |
| balanced | 3 | 2 | 6 | 166,476 | 445 | 96.9% | 3,584 | 1,977 | 0 B |
| balanced | 4 | 3 | 8 | 265,906 | 566 | 98.9% | 5,962 | 3,368 | 3.7 KiB |
| balanced | 5 | 2 | 6 | 182,780 | 643 | 99.4% | 4,253 | 2,072 | 7.9 KiB |
| balanced | 6 | 2 | 6 | 185,129 | 259 | 99.0% | 4,728 | 2,462 | 0 B |
| balanced | 7 | 2 | 6 | 188,622 | 250 | 99.7% | 4,226 | 2,397 | 2.6 KiB |
| balanced | 8 | 2 | 6 | 189,547 | 259 | 99.7% | 4,032 | 2,039 | 0 B |
| balanced | 9 | 2 | 6 | 190,741 | 171 | 99.8% | 4,434 | 2,527 | 0 B |
| balanced | 10 | 2 | 6 | 191,561 | 316 | 99.7% | 4,367 | 4,111 | 2.4 KiB |
| balanced | 11 | 2 | 6 | 192,820 | 161 | 98.8% | 4,272 | 3,232 | 0 B |
| balanced | 12 | 2 | 6 | 197,562 | 265 | 99.8% | 4,557 | 2,965 | 0 B |
| balanced | 13 | 2 | 6 | 198,288 | 317 | 98.9% | 4,570 | 3,670 | 0 B |
| balanced | 14 | 2 | 6 | 202,592 | 202 | 99.8% | 4,748 | 2,929 | 0 B |
| balanced | 15 | 2 | 6 | 203,190 | 138 | 99.9% | 4,500 | 3,073 | 0 B |

</details>

## Benchmark 3 — End-to-End Agent Quality A/B Eval

> **Pricing note:** actual_billed_usd is summed directly from provider-reported cost_usd in SQLite (cost_provenance='proxy_priced' when any row > 0, else 'unpriced_or_free_tier'). equiv_sonnet4_usd and equiv_gpt41_usd are synthetic reference estimates at published list rates. · **Cost provenance:** `proxy_priced`

### Per-Mode Summary

| Mode | Pass@1 | Avg Turns | Avg Uncached In | Cache Hit % | Failed Edit Rate | Median TTFT | Avg Wall Time | Proxy p50 / p95 (µs) | Actual Billed USD | Equiv. Sonnet 4 USD | Equiv. GPT-4.1 USD |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Passthrough | 95.8% (23/24) | 4.96 | 10 | 81.6% | 0.0% (0/37) | 1,046 ms | 19.0 s | 502 / 1,184 | $0.2448 | $5.3991 | $2.4554 |
| Safe | 95.8% (23/24) | 5.04 | 10 | 82.0% | 0.0% (0/35) | 1,030 ms | 19.3 s | 592 / 1,260 | $0.2453 | $5.4249 | $2.5025 |
| Balanced | 91.7% (22/24) | 5.29 | 11 | 82.8% | 0.0% (0/31) | 1,028 ms | 20.2 s | 614 / 1,237 | $0.2459 | $5.4733 | $2.6143 |

> **Why short-task total billed USD is nearly flat:** On short ~5-turn tasks, the fixed system prompt dominates total billed tokens, and slightly higher average turns (`4.96` → `5.29` in `balanced`) offset small `tool_result` savings (`$0.2448` → `$0.2459`). Contrast with the longer 15-turn live Anthropic session in Benchmark 2C, where `balanced` achieved **-22.3%** cache writes and **-6.2%** billed USD.

> **Task-level accuracy delta:** `js_07_template_engine` (passed in `passthrough`, failed in `balanced`).

### Per-Task Side-by-Side Results

| Task | Lang | Passthrough (Pass / In Tok / Turns / Wall) | Safe (Pass / In Tok / Turns / Wall) | Balanced (Pass / In Tok / Turns / Wall) |
| :--- | :--- | :--- | :--- | :--- |
| `js_01_event_emitter` | `node` | FAIL / 10 / 5 / 21.1s | FAIL / 14 / 7 / 25.1s | FAIL / 14 / 7 / 28.8s |
| `js_02_query_string` | `node` | PASS / 10 / 5 / 19.1s | PASS / 10 / 5 / 20.1s | PASS / 8 / 4 / 20.5s |
| `js_03_retry_backoff` | `node` | PASS / 7 / 4 / 13.6s | PASS / 8 / 4 / 15.3s | PASS / 10 / 5 / 17.2s |
| `js_04_glob_matcher` | `node` | PASS / 10 / 5 / 16.7s | PASS / 8 / 4 / 17.6s | PASS / 10 / 5 / 18.8s |
| `js_05_jwt_claims` | `node` | PASS / 8 / 4 / 14.2s | PASS / 8 / 4 / 13.8s | PASS / 8 / 4 / 12.9s |
| `js_06_circuit_breaker` | `node` | PASS / 7 / 4 / 16.0s | PASS / 8 / 4 / 16.8s | PASS / 10 / 5 / 17.7s |
| `js_07_template_engine` | `node` | PASS / 16 / 8 / 34.5s | PASS / 14 / 7 / 31.0s | FAIL / 10 / 5 / 21.0s |
| `js_08_task_queue` | `node` | PASS / 12 / 6 / 19.7s | PASS / 14 / 7 / 19.1s | PASS / 12 / 6 / 19.8s |
| `js_09_url_normalizer` | `node` | PASS / 10 / 5 / 21.9s | PASS / 8 / 4 / 23.6s | PASS / 18 / 9 / 33.9s |
| `js_10_schema_validator` | `node` | PASS / 8 / 4 / 16.2s | PASS / 8 / 4 / 16.0s | PASS / 16 / 8 / 25.9s |
| `js_11_cookie_jar` | `node` | PASS / 10 / 5 / 16.8s | PASS / 8 / 4 / 16.7s | PASS / 12 / 6 / 20.7s |
| `js_12_state_machine` | `node` | PASS / 10 / 5 / 14.8s | PASS / 10 / 5 / 15.0s | PASS / 10 / 5 / 15.3s |
| `py_01_rate_limiter` | `python` | PASS / 10 / 5 / 14.7s | PASS / 8 / 4 / 14.0s | PASS / 8 / 4 / 12.3s |
| `py_02_cron_parser` | `python` | PASS / 10 / 5 / 26.7s | PASS / 10 / 5 / 25.1s | PASS / 10 / 5 / 23.0s |
| `py_03_lru_ttl_cache` | `python` | PASS / 8 / 4 / 12.9s | PASS / 8 / 4 / 12.9s | PASS / 10 / 5 / 17.5s |
| `py_04_csv_dialect` | `python` | PASS / 10 / 5 / 24.8s | PASS / 10 / 5 / 18.1s | PASS / 10 / 5 / 22.2s |
| `py_05_semver_ranges` | `python` | PASS / 8 / 4 / 23.0s | PASS / 12 / 6 / 28.8s | PASS / 12 / 6 / 26.8s |
| `py_06_json_patch` | `python` | PASS / 8 / 4 / 16.1s | PASS / 10 / 5 / 17.9s | PASS / 8 / 4 / 17.4s |
| `py_07_dag_scheduler` | `python` | PASS / 14 / 7 / 19.9s | PASS / 10 / 5 / 19.8s | PASS / 10 / 5 / 22.7s |
| `py_08_markdown_toc` | `python` | PASS / 10 / 5 / 20.1s | PASS / 10 / 5 / 20.5s | PASS / 12 / 6 / 21.8s |
| `py_09_http_router` | `python` | PASS / 8 / 4 / 16.2s | PASS / 8 / 4 / 15.4s | PASS / 8 / 4 / 16.4s |
| `py_10_ini_interpolator` | `python` | PASS / 12 / 6 / 17.8s | PASS / 16 / 8 / 20.7s | PASS / 10 / 5 / 16.5s |
| `py_11_log_aggregator` | `python` | PASS / 10 / 5 / 16.7s | PASS / 10 / 5 / 15.9s | PASS / 8 / 4 / 15.5s |
| `py_12_diff_apply` | `python` | PASS / 10 / 5 / 21.8s | PASS / 12 / 6 / 23.3s | PASS / 10 / 5 / 20.8s |

## Per-Pass Savings Attribution

| Dataset | Mode | Logs | Dedup/Diff | Junk Guard | Query Slicer | Tool Minifier | Total New Stripped |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| Bench 1 (corpus) | Safe | 41.61 MiB | 8.81 MiB | 23.79 MiB | 0 B | 0 B | 74.20 MiB |
| Bench 1 (corpus) | Balanced | 41.61 MiB | 8.81 MiB | 23.79 MiB | 11.21 MiB | 0 B | 85.41 MiB |
| Bench 1 (corpus) | Aggressive | 41.61 MiB | 8.81 MiB | 23.79 MiB | 11.21 MiB | 531.2 KiB | 85.93 MiB |
| Bench 2 (live) | Safe | 0 B | 2.8 KiB | 11.8 KiB | 0 B | 0 B | 14.6 KiB |
| Bench 2 (live) | Balanced | 0 B | 8.2 KiB | 11.8 KiB | 4.5 KiB | 0 B | 24.5 KiB |
| Bench 2C (Anthropic live) | Safe | 0 B | 5.0 KiB | 19.4 KiB | 0 B | 0 B | 24.4 KiB |
| Bench 2C (Anthropic live) | Balanced | 0 B | 5.0 KiB | 11.5 KiB | 4.2 KiB | 0 B | 20.8 KiB |
| Bench 3 (agent eval) | Safe | 23.3 KiB | 0 B | 0 B | 0 B | 0 B | 23.3 KiB |
| Bench 3 (agent eval) | Balanced | 24.5 KiB | 0 B | 0 B | 99.5 KiB | 0 B | 123.9 KiB |

## Honest Limitations & Methodology Notes

1. **Microbenchmark power-state metadata:** `bench1_microbench.json` records OS/kernel/CPU/RAM and binary sizes; if `power_profile` / `cpu_governor` / frequency fields are absent from `metadata`, absolute µs numbers should not be assumed to reflect peak boosted AC clocks.
2. **`< 1 ms` p95 bucket caveat:** In `balanced` mode (`session_replay`), `100kb-250kb` = **2,413 µs (2.41 ms)** exceeds the 1 ms headline target.
3. **Actual billed vs. list-rate equivalent USD:** Benchmark 3 uses `cost_provenance = proxy_priced`. Synthetic `equiv_sonnet4_usd` and `equiv_gpt41_usd` values are computed solely from published list rates to allow apples-to-apples comparison across token shapes.
4. **Provider caching semantics differ:** Live `opencode-nvidia` KV-cache hits reflect OpenAI-compatible prefix caching and provider-side routing variance; deterministic Anthropic `cache_control` breakpoint invariance is audited separately in Benchmark 2A (`0` prefix breaks and `0` fail-open events across 4 modes). Live Anthropic `cache_read_input_tokens` and `cache_creation_input_tokens` are captured separately in Benchmark 2C (`bench2_cache_audit_anthropic.json`).
5. **Benchmark 3 task catalog disclosure:** Benchmark 3 tasks use prompted bugfix descriptions with generated contextual helper functions (measuring prompted multi-file repair under realistic dedup/slicing context, not open-ended bug discovery).
6. **Binary/runtime footprint symmetry:** Node.js counts runtime + reference script; Python counts the `python3` binary stub + reference script (excluding `libpython` and stdlib).
7. **Parity guarantee:** Benchmark 1 compares identical pass outputs across Blood, Node.js, and Python (`deterministic` and `fail_open_count` reported above).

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
python3 bench/run_cache_audit.py --driver opencode-nvidia
# Live Anthropic audit (isolated dir so bench2_cache_audit.json is not overwritten):
python3 bench/run_cache_audit.py --driver anthropic-http --results-dir /tmp/tf_anthropic_audit
cp /tmp/tf_anthropic_audit/bench2_cache_audit.json bench/results/bench2_cache_audit_anthropic.json

# 4. Benchmark 3 — A/B coding agent eval
python3 bench/run_agent_eval.py --driver opencode-nvidia --concurrency 2 --resume
python3 bench/run_agent_eval.py --driver claude --concurrency 2 --resume

# 5. Regenerate SVG charts & this Markdown report
python3 bench/render_charts.py --results-dir bench/results --out-dir bench/charts
python3 bench/generate_report.py --results-dir bench/results --out bench/RESULTS.md --charts-dir bench/charts

# 6. Replay your own recorded session DB locally
./transfusion bench replay --from-db ~/.transfusion/transfusion.sqlite --mode balanced
```
