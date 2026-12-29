# Matched speed check · 28 December 2026

The target is 20% less elapsed time with no loss of accuracy. Both arms used release build `ebc3d5f` through the local proxy. Times include agent startup, tool calls and follow-ups, excluding external grading. TTFT is the median time from the proxy receiving a complete first request of each turn to the first generated output chunk, including reasoning or tool output. It excludes CLI startup. No model effort changes.

| Workload | Seconds | Change | TTFT ms | Correct | Requests | Output tokens | API-equivalent USD |
|---|---:|---:|---:|---:|---:|---:|---:|
| [Haiku review](results/speed/haiku.json) | 190.27 → 197.12 | +3.6% | 1,275 → 1,080.5 | 28 → 26 / 28 | 70 → 70 | 8,215 → 13,360 | 0.8464 → 0.5503 |
| [Luna review](results/speed/luna.jsonl) | 90.54 → 92.50 | +2.2% | 1,245 → 1,436 | 9 → 12 / 14 | 34 → 29 | 1,211 → 1,209 | 0.0281 → 0.0171 |
| [Luna Click edits](results/speed/edits.jsonl) | 146.99 → 131.18 | −10.8% | 1,241 → 1,124.5 | 2 → 1 / 2 | 21 → 23 | 6,028 → 4,889 | 0.0118 → 0.0099 |

Passthrough → Balanced. Prices use recorded provider input, cache reads, writes and output at project rates. The two review workloads and editing overlapped. Quota limited the sample to one complete Luna pair per workload. A second Luna review was stopped at startup and excluded. No general speed claim follows from these samples.

Haiku ran two pairs with the same five-minute cache setting. Median first output arrived 15.3% sooner, but output volume rose 62.6%. Revisits accounted for 6.01 of the 6.85 extra seconds. Live preparation p95 was 1.646 ms in Balanced, above the 1 ms target.

Luna's first ten reads took 78.42 → 65.80 seconds and 30 → 21 requests. The four revisits took 12.12 → 26.70 seconds and 4 → 8 requests. Balanced answered all four revisits correctly versus two for passthrough. The Click pair saw no source slicing and Balanced missed the second fix. Its shorter time cannot count as a win.

## CLI overhead

After the live runs started, commit `a68aca6` reduced the embedded listener and child wait intervals to 10 ms. This trades more frequent wakeups for faster exit. [Twenty alternating pairs](results/speed/wrapper.json) running /usr/bin/true took 113.6 → 15.4 ms median. This measures the wrapper alone. The standalone server retains its listener interval. No live timing above includes this improvement.

## Reproduce

Run from the repository root with the [live prerequisites](LONG-SESSIONS.md#reproduction) and fresh output paths. The first three commands consume quota.

```sh
python3 bench/run_luna.py --rounds 1 --out /tmp/review.jsonl
python3 bench/run_luna.py --repos click --rounds 1 --tasks 2 --out /tmp/click.jsonl
python3 bench/run_long_session.py --cache-ttl 5m --rounds 2 --concurrency 2 --out /tmp/haiku.json
for file in bench/results/speed/{haiku.json,luna.jsonl,edits.jsonl}; do python3 bench/compare_sessions.py "$file"; done
python3 bench/time_wrapper.py /tmp/baseline ./transfusion
```
