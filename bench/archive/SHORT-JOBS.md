# Short coding jobs

Use this option for a fresh Claude Code task that needs only local files and a shell.

```sh
./transfusion run --mode=safe --local-tools -- claude -p "Fix the failing parser test and run the suite"
```

Claude starts with Bash, Read, Edit, Write, Glob and Grep. It skips configured MCP servers and disables skills and slash commands for this invocation. Keep the normal command for work that needs those capabilities. The option leaves permissions, model, reasoning effort and cache lifetime alone. It does not sandbox the shell.

## Results

Across four generated fixes run twice per model, Safe with local tools cost less in all 16 Claude pairs and finished sooner in 14. Each arm solved 12 of 16 attempts. Both missed the event-emitter fix every time.

| Model and option | API-equivalent USD | Total seconds | Passed | New input including writes |
|---|---:|---:|---:|---:|
| Haiku 5.5, local tools + Safe | 0.06641 → 0.04039 (−39.2%) | 161.0 → 129.7 (−19.4%) | 6 → 6 / 8 | −42.5% |
| Sonnet 5.6, local tools + Safe | 1.0960 → 0.5776 (−47.3%) | 163.4 → 133.5 (−18.3%) | 6 → 6 / 8 | −52.6% |
| GPT-6 Luna, Safe | 0.01562 → 0.01585 (+1.5%) | 154.7 → 146.4 (−5.4%) | 7 → 6 / 8 | +1.5% |

Claude cache writes fell 44.1% on Haiku and 54.6% on Sonnet. Output fell 7.8% and 7.0%. The size of the savings depends on what the client normally loads. Luna solved fewer tasks and took 24.4 seconds per solve versus 22.1 for passthrough. Its lower total time does not establish a speedup.

An earlier 24-attempt pilot tested Safe plus a prompt asking for focused reads and concise output. All arms solved 3/4. Time increased 2.4% for Haiku, 1.9% for Sonnet and 11.9% for Luna. Costs changed +3.0%, −5.3% and +10.7% respectively. The brief stayed in the benchmark only. All 72 attempts across the two experiments had complete proxy usage records and zero fail-open events.

## Study design

The [runner](short_jobs.py) uses the first two Python and first two JavaScript tasks in the [catalog](tasks/catalog.py). Each prompt names a file and describes the bugs. Each attempt starts in a new generated repository. The grader overlays edits on a pristine copy and runs visible and hidden tests. Changes to protected tests disqualify the attempt.

Each pair compares proxy passthrough with Safe mode. The Claude variant also uses the six-tool option. The Luna variant uses Safe alone. Order alternates by task and reverses in the second round. The agents run serially within each comparison. Different models ran concurrently, and the Claude pilot and repeated runs overlapped briefly. Provider cache state and machine load were uncontrolled. Both Claude arms request five-minute caching. Codex uses medium effort over HTTP Responses in both arms.

Dollars are API-equivalent costs using the project's per-request prices for provider-reported input, cache reads, cache writes and output. They do not measure changes to subscription bills. Elapsed seconds include agent startup, inference, tools, retries and shutdown, excluding external grading. The totals include failed fixes. A job with missing or unpriced telemetry stops the runner. The [raw results](results/short/) contain request counts, usage, timing and outcomes without prompts or source text.

Four distinct tasks cannot establish general accuracy or savings. The Claude comparison measures the combined effect of limiting tools and enabling Safe. The control runs through the same proxy, so this does not measure the overhead versus direct connections.

## Reproduction

Use an authenticated Claude Code and Codex installation, Python 3 and Node. These commands consume live quota. Run from the repository root with fresh output paths.

```sh
blood build --release -o ./transfusion
python3 bench/short_jobs.py ./transfusion haiku /tmp/haiku-local.jsonl --profile local --rounds 2
python3 bench/short_jobs.py ./transfusion sonnet /tmp/sonnet-local.jsonl --profile local --rounds 2
python3 bench/short_jobs.py ./transfusion luna /tmp/luna-safe.jsonl --profile safe --rounds 2
python3 bench/short_report.py bench/results/short/*.jsonl
```

To repeat the pilot, use `--profile brief --rounds 1` for each model with a separate output path. The pilot passed the brief through an experimental wrapper. The runner now appends the same text directly to the task. The release build used the working tree with the service and terminal app changes present. The final CLI also stops scanning for conflicting flags at the child argument separator.
