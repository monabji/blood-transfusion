# Pre-launch live study (2026-12-28)

Claude Code 2.1.358 with Haiku 5.5. Every arm requested the same 5-minute cache lifetime and ran through the
proxy, so cache settings do not explain any difference. Costs are list-rate USD from
provider-reported usage. One run per task and arm. Phase 6 stays paused.

## What changed

1. **Balanced has a savings floor.** It slices source only when that removes at least 16 KiB.
2. **"Basic statistics module" is not a password.** The credential screen read the English word *basic* as an
   HTTP auth scheme and skipped compression for the whole file.
3. **A backticked function name focuses the slice** even without an underscore, as in `save`.

## Long review sessions

[Three sessions per arm](results/prelaunch/long-session.json), 14 turns each, over ten CPython modules.
Ten turns read a whole module. Four return to functions that earlier prompts never named.

| | Passthrough | Balanced |
|:--|--:|--:|
| Correct answers | 42/42 | 42/42 |
| Cost | $1.1912 | $0.6225 (**-47.7%**) |
| Same tokens without Haiku's price for prompts over 100K tokens | $0.2734 | $0.1773 (-35.1%) |
| New cached input tokens | 854,675 | 478,519 (-44.0%) |
| Final prompt tokens (mean) | 293,841 | 168,458 |
| Output tokens | 11,484 | 12,950 (+12.8%) |
| Time | 480 s | 488 s (+1.5%) |

The largest single-turn gap was 10.9x, on turn 4. Passthrough had crossed 100,000 tokens, where Haiku costs
five times as much, and Balanced had not. By turn 10 the gap was 1.8x. On the four return turns Balanced cost
**30% more** ($0.2361 against $0.1811) because it had to fetch omitted code. This workload is read-heavy and
makes no edits, so it shows a favourable case.

## Coding tasks

24 generated bug fixes, compared with passthrough runs made at the same time.

| Build | Passed (passthrough / variant) | Cost | 95% interval | Time | Output tokens |
|:--|:--|--:|:--|--:|--:|
| [Before](results/prelaunch/coding-before.json), Balanced | 22 / 23 | +9.6% | +4.0 to +15.9% | +18.0% | +25.7% |
| Before, Balanced keeping the `Fix` target whole | 22 / 23 | +5.4% | +1.6 to +9.4% | +11.9% | +20.4% |
| [After](results/prelaunch/coding-after.json), Balanced | 23 / 23 | -0.2% | -4.5 to +3.9% | -0.6% | -1.0% |

Three tasks on this repository's own code passed 3/3 in every arm. After the change Balanced cost $0.0368
against $0.0340. Three tasks cannot separate that from noise.

**Why slicing hurt.** On the 15 sliced tasks the agent made 101 tool calls against 71 and 89 requests against
67. It opened files with Read 16 times, and never did without compression. A 12 KB file saves about $0.0003
when sliced. One more request costs about $0.0006.

**Why these tasks cannot get much cheaper.** Claude Code's own first request is about 60% of all newly cached
tokens, and Transfusion must not change it.

The repair-target rule is not worth shipping. It fires rarely because Claude often reads with `cat`, which
gives the proxy no path, and the savings floor does better. `--preserve-repair-targets` stays unavailable.

## Launch thresholds

| Threshold | Coding tasks | Long review sessions |
|:--|:--|:--|
| 35% lower task cost | missed (-0.2%) | met (-47.7%) |
| 20% faster | missed (-0.6%) | missed (+1.5%) |
| 1.5x faster first token on large prefills | not measured | missed (2,499 against 2,741 ms from turn 4, summed per turn) |
| No accuracy regression | none seen (23 / 23) | none seen (42 / 42) |
| Live proxy p95 under 1 ms | met (756 µs) | not established (2.8 ms p95 summed per turn) |
| No prompt-cache breaks | none in the offline audit | none in the audit or in 204 consecutive live requests |

## Reproduce

These commands use provider quota.

```sh
python3 bench/run_long_session.py --cache-ttl 5m --rounds 3 --concurrency 6 --out /tmp/long.json
python3 bench/run_agent_eval.py --driver claude --cache-ttl 5m --modes passthrough,balanced --concurrency 4 \
  --jsonl /tmp/coding.jsonl --out-json /tmp/coding.json --out-csv /tmp/coding.csv
python3 bench/compare_agent_runs.py /tmp/coding.json
```
