# Short jobs with MCP and skills available

For a new task where you already know the file, give the agent its opening lines in the first message. Supply the task as an argument. The excerpt uses stdin, so do not pipe another prompt into this command.

```sh
./transfusion run --mode=safe --stable-prompt --context-file src/parser.py -- claude -p "Fix the failing parser tests"
./transfusion run --mode=safe --codex-chatgpt --context-file src/parser.py -- codex exec -m gpt-6-luna "Fix the failing parser tests"
```

Use a trusted file you intend to send to the model. The wrapper reads one explicitly named regular file up to 256 KiB, skips recognized sensitive paths and credential patterns, and sends at most 80 complete lines or 3,500 bytes of source. It marks the omitted tail by line number. The excerpt is from the beginning of the file even when the bug is near the end. The agent can still read any range. Claude's optional stable prompt flag moves dynamic system sections into the user message before the first request. Neither option disables MCP or skills.

## Results

Across the complete pairs, usage cost fell on 18 of 24 fixes. Claude finished sooner overall. Luna solved two more tasks but took longer in five of eight pairs.

| Model | API-equivalent USD | Total seconds | Passed | Cost wins | Time wins |
|---|---:|---:|---:|---:|---:|
| Haiku 5.5 | 0.06989 → 0.06211 (−11.1%) | 161.0 → 154.9 (−3.8%) | 7 → 7 / 8 | 6/8 | 5/8 |
| Sonnet 5.6 | 1.00028 → 0.85384 (−14.6%) | 147.3 → 136.6 (−7.2%) | 7 → 7 / 8 | 7/8 | 6/8 |
| GPT-6 Luna | 0.02209 → 0.02046 (−7.4%) | 134.0 → 137.4 (+2.5%) | 6 → 8 / 8 | 5/8 | 3/8 |

The optimized arms started with more cached input. Across eight starts the Claude second request (after a small initial request) read 62,622 → 75,462 cached tokens for Haiku and 62,615 → 74,537 for Sonnet. Luna's first requests read 33,536 → 38,400. Some of the cost difference may come from this imbalance. The previously reported six-tool results used a different workload and configuration.

**Luna retry.** The seventh pair passed but one HTTP 200 stream lacked usage. The runner stopped. We repeated both sides with `--start-pair 7` and finished task eight. The [original pair](results/full-tools/luna-interrupted.jsonl) took 21.823 → 83.530 seconds. Including it brings all-attempt time to 155.864 → 220.927 seconds. All-attempt cost is unknown. In the eight fully measured pairs, Luna cost per solved task fell from $0.00368 to $0.00256. This depends on two additional solves and excludes the interrupted pair.

[Haiku](results/full-tools/haiku.jsonl), [Sonnet](results/full-tools/sonnet.jsonl) and [Luna](results/full-tools/luna.jsonl) contain the complete pairs. All 24 optimized jobs accepted the excerpt. The small sample does not establish a general speed or accuracy gain.

## Controls and limits

Eight generated bug fixes per model, one attempt per task per arm. The first four repeat the earlier study's tasks, the next four broaden the set. Each prompt already names its target file. This benchmark favors bugs near the top and does not measure file discovery. The comparison is proxy passthrough versus Safe with the excerpt and, for Claude only, stable prompt sections. The study measures the combination. Both arms retain the user's configuration, with web search and subagents switched off in both Codex arms. Earlier Luna runs ignored user configuration, so their totals are not comparable.

Claude requested a five-minute cache in both arms. Codex used medium effort in both arms. Order alternated within each model. Models ran concurrently, with some overlap with local builds and separate capability probes. Provider cache warmth and machine load varied. Elapsed time includes startup through shutdown. Tests run independently on a clean copy after each attempt. Costs include failed attempts and use per-request provider input, cache reads, writes and output at project rates. These are API equivalents. Subscription charges were not measured.

In separate live checks all three models returned distinct values from a temporary MCP tool, a project skill and the excerpt. The tool value was generated only when its server ran and the call wrote a receipt. This checks one integration per client. It does not measure general tool selection accuracy.

The live runs used a development release build with the pending UI and service work. Afterward the wrapper added checks for resolved sensitive paths and missing prompts. The final build delivered byte-identical stdin for all eight fixtures.

## Reproduce

Use fresh output paths, signed-in clients, Python 3 and Node. The job runner and capability probes consume provider quota.

```sh
blood build --release -o ./transfusion
for model in haiku sonnet luna; do
  python3 bench/short_jobs.py ./transfusion "$model" "/tmp/$model-full.jsonl" --profile full --extended
  python3 bench/short_report.py "/tmp/$model-full.jsonl"
done
python3 bench/short_capabilities.py ./transfusion claude-haiku-5-5
python3 bench/short_capabilities.py ./transfusion claude-sonnet-5-6
python3 bench/short_capabilities.py ./transfusion gpt-6-luna
```
