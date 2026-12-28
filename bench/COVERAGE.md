# Source coverage and repeat reads

On December 28, 2026, two concurrent Claude Code sessions used Haiku 5.5, Balanced mode, the same 5-minute cache policy and the same ten CPython modules. The first ten questions named functions. Four more asked about different functions later. Python's AST supplied the answer key. This checks one read-heavy review, with no code edits.

| Metric | [Previous Balanced](results/coverage/control.json) | [Updated Balanced](results/coverage/window.json) |
|---|---:|---:|
| Correct | 14/14 | 14/14 |
| API-equivalent cost | $0.37804 | $0.15534 |
| At ordinary rates throughout | $0.08761 | $0.04660 |
| Wall time | 115.78 s | 82.63 s |
| Requests | 37 | 30 |
| Bash calls | 11 | 1 |
| Output tokens | 8,380 | 3,353 |
| New input including writes | 250,893 | 139,241 |
| Requests with cache reads | 37/37 | 30/30 |
| Cached input share | 95.40% | 95.18% |
| Median first output per request | 1,336 ms | 1,054 ms |
| Median first request of each turn | 1,304 ms | 992 ms |

The new build identified contiguous line ranges for named definitions in the excerpt footer. On questions 2–10 the new session used just one Read each. Each revisit still took a Read. The previous build produced considerably more output than in the [earlier study](COMPACT.md), so the 59% cost reduction and 60% output reduction in this pair may overstate typical savings. Different model choices, provider caching and load can affect both runs. The measurements cannot establish causation from one pair.

For context, the earlier passthrough session took 82.22 s, used 3,120 output tokens and cost $0.34821. Compared with that separate baseline the new run was 55% cheaper but took 0.5% longer and used 7.5% more output. Median TTFT improved 1.27× versus concurrent Balanced and 1.19× versus earlier passthrough. The 1.5× target remains open. TTFT includes tool and reasoning events and excludes CLI startup.

## Verification

The previous and updated builds used the same working tree apart from the slicer changes in c172e9a and its version increment. Both included local service and UI work. Their source hashes, Python version, cache policy and model are recorded in the JSON files. The runner checks reported input, reads and output against proxy telemetry. Costs include all model calls at project rates. The ordinary-rate comparison removes the long-context premium.

Offline, the nested callback fix kept the requested function in 10/10 Luna-format files, up from 9/10. The missed callback was inside TemporaryDirectory._rmtree in tempfile.py. Input grew from 196,888 to 198,820 bytes across those files. Haiku-format initial coverage stayed 10/10. Neither plan contained the four unasked revisit targets in its initial excerpts. The existing scan of 3,319 slices passed the line and omission checks using the repaired four-column TSV reader. This scan checks source preservation without a query. Quoted query cases have separate Blood tests.

Recheck which requested functions stay intact, without using quota.

```sh
blood build --release transfusion.skip_scan.main -o /tmp/skip_scan
python3 bench/review_coverage.py /tmp/skip_scan
```

Compare saved results without using quota.

```sh
python3 bench/review_pair.py bench/results/coverage/control.json bench/results/coverage/window.json
python3 bench/review_pair.py bench/results/compact/long-haiku.json bench/results/coverage/window.json --before passthrough
```

For live replication, run the following once for each binary with distinct output paths.

```sh
python3 bench/run_long_session.py --binary ./transfusion --arms balanced --rounds 1 --cache-ttl 5m --out /tmp/review.json
```
