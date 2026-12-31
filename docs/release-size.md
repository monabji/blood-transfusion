# Native release size

The release workflow and the installer's source fallback now pass `--opt=s` to
Blood 0.0.24. The README, website source command and demo build hint use the
same flag. A plain `blood build --release` still produces the baseline.
No application source, dependencies, runtime options or packaging formats changed.
The original Linux binary was already stripped. Both builds keep Blood's location
and blame metadata. Neither requires a runtime unpacker.

## Measurements

Local Linux x86_64 builds of Transfusion 0.2.0, using decimal MB.
Times are p95 in microseconds from one `bench-spike` run per build.
The last column exercises the 4,500-function Rust file.

| Release flags | Executable bytes | Approx. tar.gz MB | Cold safe | Cold balanced | Warm LRU | Slicer stress |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Default | 11,753,944 | 5.66 | 263 | 295 | 9 | 625 |
| `--opt=s` | 9,288,152 | 4.62 | 266 | 303 | 11 | 628 |
| `--opt=z` | 7,715,288 | 3.85 | 462 | 421 | 23 | 1,101 |

The selected build saves 2,465,792 bytes (21.0%). Five further runs passed
the benchmark, with slicer stress p95 between 611 and 628 microseconds.
The smaller `z` build exceeded the 1 ms target in the stress case.
Adding either `--lto=thin` or `--lto=full` to `--opt=s` produced a byte-identical
executable on this machine, so the build leaves LTO at its default.
Timing varies with hardware and load. Other release platforms may produce
different sizes and timings.

Independent Linux verification measured tools p95 rising from 348 to
421–467 µs and deduplication from 79 to 97–101 µs. All 13 benchmark checks
remained below 1 ms. Across the mixed-size 500-request balanced replay,
including larger requests, session p95 was 1.843 ms before and 1.815 ms after.

The table uses default gzip compression for comparison. Release packaging
now uses gzip level 9, reducing the selected archive to about 4.60 MB.
The extracted executable and the tar.gz format are unchanged.

## TUI dependency audit

The app uses the TUI runtime, terminal drawing, layout tokens and text input.
The Ctrl+P command palette calls `tui.filter_commands` in
`src/ui/state.blood`. For a nonempty query, Blood 0.0.24 constructs a
`fuzzy.Matcher` to rank the results. Removing `fuzzy` would affect command
search. No TUI dependencies were removed.

## Verification and rollback

Run from the project root with Blood on PATH.

```sh
set -eu
tmp=$(mktemp -d)
blood check && blood lint
blood test
blood test --release
blood build --release -o "$tmp/baseline"
blood build --release --opt=s -o ./transfusion
python3 bench/generate_corpus.py --out "$tmp/corpus.jsonl" --sample-out "$tmp/sample.jsonl"
python3 scripts/check-release-size.py "$tmp/baseline" ./transfusion "$tmp/corpus.jsonl"
./transfusion bench-spike
tar -cf - ./transfusion | gzip -9 > "$tmp/transfusion.tar.gz"
wc -c "$tmp/baseline" ./transfusion "$tmp/transfusion.tar.gz"
```

Both test suites passed 570 tests. Blood's release test runner uses O3,
so the comparison script also exercises the actual executables. It checks
help and version output, deterministic per-request hashes, filter decisions,
byte savings and the full 15-turn cache report with a restart at turn 8.
All 500 generated requests and 37 cache breakpoints matched in each of
safe, balanced, aggressive and passthrough modes. A separate loopback test sent
malformed JSON, binary data and an empty body through both proxies to a local
HTTP server. Each body arrived unchanged. No external provider was contacted
and no billing measurements were made.

Release CI runs the comparison on the checked-in 20-request sample and
the same cache trajectory before packaging. It also reports `bench-spike`
on each release binary. Timing is advisory because shared runner load varies.
The comparison still blocks packaging on a mismatch.

To revert locally, rebuild with
`blood build --release -o ./transfusion`. To revert distribution, remove
`--opt=s` from the release and installer commands and remove the CI size
comparison, which requires a smaller candidate.
