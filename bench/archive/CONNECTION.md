# Warming the upstream connection: no gain, not shipped

The idea was to open the first provider connection while the CLI loads, using one unauthenticated `HEAD` request. A local test confirmed that the warmup and the first real request shared one connection. Live, it did not help.

Twelve paired one-line Haiku 5.5 prompts through Claude Code in Safe mode, December 28, 2026, alternating which arm ran first:

| Metric | Cold start | Warmed |
|---|---:|---:|
| Median TTFT | 914 ms | 898 ms |
| Mean TTFT | 902 ms | 900 ms |
| Total CLI time | 56.86 s | 55.99 s |
| Correct | 12/12 | 12/12 |

The warmed arm had lower TTFT in 6 of 12 pairs and finished sooner in 7. The first four pairs looked better (median 921 → 875 ms), and the next eight erased that lead. Costs differ only because of cache warmth, so they are not compared.

Luna reached the account usage limit after two complete pairs. Those attempts and the HTTP 429 are kept, with no conclusion drawn.

The `--warm-connection` option was removed. The [patch](results/connection/warm-connection.patch), [Haiku runs](results/connection/haiku.jsonl) and [partial Luna runs](results/connection/luna-partial.jsonl) are saved. The patch is against the tree that includes the background service work (`src/service/`), so it does not apply to earlier commits. To repeat the test, apply it there, build, and run the following, which uses live quota:

```sh
python3 bench/connection_start.py ./transfusion haiku /tmp/connection.jsonl --pairs 8
```
