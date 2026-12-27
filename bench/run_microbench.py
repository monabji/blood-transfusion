#!/usr/bin/env python3
"""Benchmark 1 runner: compares Blood, Node.js, and Python on the shared corpus.

Captures internal peak RSS (VmHWM), external per-child peak RSS (wait4 ru_maxrss),
binary/runtime sizes, machine metadata, optional real-DB replay, and emits:
  - bench/results/bench1_microbench.json
  - bench/results/bench1_latency_by_bucket.csv
  - bench/results/bench1_pass_attribution.csv
"""

import argparse
import csv
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from generate_corpus import MANIFEST, corpus_digest, manifest_mismatch


def run_cmd_capture_rss(cmd):
    """Spawn cmd and capture its exact external peak RSS (KiB) via os.wait4."""
    with tempfile.TemporaryFile(mode="w+t") as out, tempfile.TemporaryFile(mode="w+t") as err:
        proc = subprocess.Popen(cmd, stdout=out, stderr=err)
        _, status, rusage = os.wait4(proc.pid, 0)
        proc.returncode = returncode = os.waitstatus_to_exitcode(status)
        out.seek(0)
        err.seek(0)
        stdout, stderr = out.read(), err.read()
    # On Linux, ru_maxrss is in KiB.
    ext_rss_kib = int(rusage.ru_maxrss)
    if returncode != 0:
        raise RuntimeError(
            f"command failed ({returncode}): {' '.join(cmd)}\nstdout:\n{stdout}\nstderr:\n{stderr}"
        )
    return ext_rss_kib, stdout, stderr


def get_version(cmd):
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        out = (proc.stdout or proc.stderr or "").strip().splitlines()
        return out[0] if out else "unknown"
    except Exception:
        return "unknown"


def get_cpu_model():
    try:
        with open("/proc/cpuinfo", "r", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("model name"):
                    return line.split(":", 1)[1].strip()
    except Exception:
        pass
    return platform.processor() or "unknown"


def get_total_ram_kib():
    try:
        with open("/proc/meminfo", "r", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("MemTotal:"):
                    return int(line.split()[1])
    except Exception:
        pass
    return 0


def safe_file_size(path_str):
    if not path_str:
        return 0
    try:
        return os.path.getsize(os.path.realpath(path_str))
    except OSError:
        return 0


def cpu_setting(name):
    try:
        return (Path("/sys/devices/system/cpu/cpu0/cpufreq") / name).read_text().strip()
    except OSError:
        return None


def collect_machine_metadata(transfusion_bin, python_ref, node_ref):
    python_bin = shutil.which("python3") or sys.executable
    node_bin = shutil.which("node") or ""
    freq = cpu_setting("scaling_cur_freq")
    try:
        profile = subprocess.check_output(
            ["powerprofilesctl", "get"], stderr=subprocess.DEVNULL, text=True, timeout=2
        ).strip()
    except (OSError, subprocess.SubprocessError):
        profile = None
    return {
        "os": platform.system(),
        "kernel": platform.release(),
        "arch": platform.machine(),
        "cpu_model": get_cpu_model(),
        "power_profile": profile or "unknown",
        "cpu_governor": cpu_setting("scaling_governor") or "unknown",
        "cpu_freq_khz": int(freq) if freq and freq.isdecimal() else None,
        "cpu_cores": os.cpu_count() or 0,
        "ram_total_kib": get_total_ram_kib(),
        "versions": {
            "blood": get_version([transfusion_bin, "--version"]),
            "python": get_version([python_bin, "--version"]),
            "node": get_version([node_bin, "--version"]) if node_bin else "missing",
        },
        "sizes_bytes": {
            "transfusion_bin": safe_file_size(transfusion_bin),
            "python_bin": safe_file_size(python_bin),
            "python_ref": safe_file_size(python_ref),
            "node_bin": safe_file_size(node_bin),
            "node_ref": safe_file_size(node_ref),
        },
    }


def write_buckets_csv(out_path, runs):
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    fieldnames = ["mode", "engine", "scope", "size_bucket", "count", "p50_us", "p95_us", "p99_us", "mean_us"]
    with open(out_path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fieldnames)
        w.writeheader()
        for mode, eng_map in runs.items():
            for eng, rep in eng_map.items():
                for scope in ("session_replay", "cold_isolated"):
                    buckets = rep.get(scope, {}).get("by_bucket", {})
                    for bkt in sorted(buckets):
                        stats = buckets[bkt]
                        w.writerow(
                            {
                                "mode": mode,
                                "engine": eng,
                                "scope": scope,
                                "size_bucket": bkt,
                                "count": stats.get("count", 0),
                                "p50_us": stats.get("p50_us", 0),
                                "p95_us": stats.get("p95_us", 0),
                                "p99_us": stats.get("p99_us", 0),
                                "mean_us": stats.get("mean_us", 0.0),
                            }
                        )


def write_attribution_csv(out_path, runs):
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    fieldnames = [
        "mode",
        "engine",
        "orig_bytes",
        "sent_bytes",
        "new_stripped_bytes",
        "replayed_stripped_bytes",
        "logs_bytes",
        "dedup_bytes",
        "junk_bytes",
        "slicer_bytes",
        "tools_bytes",
        "system_bytes",
    ]
    with open(out_path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fieldnames)
        w.writeheader()
        for mode, eng_map in runs.items():
            for eng, rep in eng_map.items():
                sav = rep.get("savings", {})
                pb = sav.get("pass_bytes", {})
                w.writerow(
                    {
                        "mode": mode,
                        "engine": eng,
                        "orig_bytes": sav.get("orig_bytes", 0),
                        "sent_bytes": sav.get("sent_bytes", 0),
                        "new_stripped_bytes": sav.get("new_stripped_bytes", 0),
                        "replayed_stripped_bytes": sav.get("replayed_stripped_bytes", 0),
                        "logs_bytes": pb.get("logs", 0),
                        "dedup_bytes": pb.get("dedup", 0),
                        "junk_bytes": pb.get("junk", 0),
                        "slicer_bytes": pb.get("slicer", 0),
                        "tools_bytes": pb.get("tools", 0),
                        "system_bytes": pb.get("system", 0),
                    }
                )


def check_corpus(corpus, manifest_path=MANIFEST):
    """Identify the measured corpus, warning if it is not the published one."""
    digest = corpus_digest(corpus)
    try:
        manifest = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
        mismatch = manifest_mismatch(digest, manifest)
    except (OSError, ValueError, KeyError) as exc:
        mismatch = f"cannot check corpus against {manifest_path}: {exc!r}"
    if mismatch:
        print(f"WARNING: {mismatch}\nResults are not comparable with the published ones.",
              file=sys.stderr)
    return {
        "corpus_sha256": digest["corpus_sha256"],
        "corpus_matches_manifest": mismatch is None,
    }


def check_measured_runs(mode, runs, expected_ids):
    """Check the actual timed corpus too, without timing another replay."""
    if not expected_ids or len(set(expected_ids)) != len(expected_ids):
        raise ValueError("Expected a nonempty corpus with unique payload IDs")
    reference = {}
    for engine in ("blood", "node", "python"):
        report = runs[engine]
        rows = report["per_payload"]
        if (not report["deterministic"] or report["determinism_mismatches"]
                or report["fail_open_count"]):
            raise ValueError(f"{mode}/{engine}: nondeterminism or fail-open during replay")
        if (report["corpus_count"] != len(expected_ids) or len(rows) != len(expected_ids)
                or {row["id"] for row in rows} != set(expected_ids)):
            raise ValueError(f"{mode}/{engine}: missing, unexpected or duplicate payloads")
        for row in rows:
            digest = row["sha256"]
            signature = (digest, row["orig_bytes"], row["sent_bytes"], sorted(row["passes"]))
            if (not digest or len(digest) != 64 or row["fail_open"]
                    or reference.setdefault(row["id"], signature) != signature):
                raise ValueError(f"{mode}/{engine}: parity failure for {row['id']}")


def main():
    parser = argparse.ArgumentParser(description="Run TRANSFUSION Benchmark 1 microbenchmark suite.")
    parser.add_argument("--corpus", default="bench/data/corpus_500.jsonl")
    parser.add_argument("--sample-corpus", default="bench/fixtures/sample_corpus.jsonl")
    parser.add_argument("--modes", default="safe,balanced,aggressive")
    parser.add_argument("--iters", type=int, default=3)
    parser.add_argument("--warmup", type=int, default=1)
    parser.add_argument("--transfusion-bin", default="./transfusion")
    parser.add_argument("--python-ref", default="bench/ref_python/transfusion_ref.py")
    parser.add_argument("--node-ref", default="bench/ref_node/transfusion_ref.mjs")
    parser.add_argument("--real-db", default="")
    parser.add_argument("--skip-parity", action="store_true",
                        help="Skip the sample preflight and measured-corpus parity checks")
    parser.add_argument("--out-json", default="bench/results/bench1_microbench.json")
    parser.add_argument("--out-buckets-csv", default="bench/results/bench1_latency_by_bucket.csv")
    parser.add_argument("--out-attribution-csv", default="bench/results/bench1_pass_attribution.csv")
    args = parser.parse_args()

    # 1. Generate corpus if missing
    if not os.path.exists(args.corpus):
        print(f"Corpus {args.corpus} missing; generating via bench/generate_corpus.py...")
        gen_cmd = [
            sys.executable,
            "bench/generate_corpus.py",
            "--out",
            args.corpus,
            "--sample-out",
            args.sample_corpus,
        ]
        subprocess.run(gen_cmd, check=True)

    corpus_identity = check_corpus(args.corpus)

    # 2. Verify cross-engine parity first unless skipped
    if not args.skip_parity:
        print("Running cross-engine parity check...")
        parity_cmd = [
            sys.executable,
            "bench/verify_parity.py",
            "--corpus",
            args.sample_corpus,
            "--transfusion-bin",
            args.transfusion_bin,
            "--python-ref",
            args.python_ref,
            "--node-ref",
            args.node_ref,
            "--modes",
            args.modes,
        ]
        subprocess.run(parity_cmd, check=True)

    modes = [m.strip() for m in args.modes.split(",") if m.strip()]
    metadata = collect_machine_metadata(args.transfusion_bin, args.python_ref, args.node_ref)
    runs = {}
    if not args.skip_parity:
        with open(args.corpus, encoding="utf-8") as corpus:
            expected_ids = [json.loads(line)["id"] for line in corpus if line.strip()]

    with tempfile.TemporaryDirectory(prefix="transfusion-bench1-") as tmpdir:
        tmp = Path(tmpdir)
        for mode in modes:
            runs[mode] = {}
            cmds = {
                "blood": [
                    args.transfusion_bin,
                    "bench",
                    "replay",
                    "--corpus",
                    args.corpus,
                    "--mode",
                    mode,
                    "--iters",
                    str(args.iters),
                    "--warmup",
                    str(args.warmup),
                    "--out",
                    str(tmp / f"blood_{mode}.json"),
                ],
                "node": [
                    "node",
                    args.node_ref,
                    "--corpus",
                    args.corpus,
                    "--mode",
                    mode,
                    "--iters",
                    str(args.iters),
                    "--warmup",
                    str(args.warmup),
                    "--out",
                    str(tmp / f"node_{mode}.json"),
                ],
                "python": [
                    sys.executable,
                    args.python_ref,
                    "--corpus",
                    args.corpus,
                    "--mode",
                    mode,
                    "--iters",
                    str(args.iters),
                    "--warmup",
                    str(args.warmup),
                    "--out",
                    str(tmp / f"python_{mode}.json"),
                ],
            }
            for eng, cmd in cmds.items():
                print(f"Running {eng} [{mode}] (iters={args.iters}, warmup={args.warmup})...")
                ext_rss_kib, _, _ = run_cmd_capture_rss(cmd)
                with open(tmp / f"{eng}_{mode}.json", "r", encoding="utf-8") as fh:
                    rep = json.load(fh)
                rep["external_peak_rss_kib"] = ext_rss_kib
                runs[mode][eng] = rep
            if not args.skip_parity:
                check_measured_runs(mode, runs[mode], expected_ids)
                print(f"Verified {len(expected_ids)} measured payloads [{mode}] across all engines.")

        real_db_replay = None
        if args.real_db and os.path.exists(args.real_db) and os.path.getsize(args.real_db) > 0:
            real_out = tmp / "blood_real_db.json"
            real_cmd = [
                args.transfusion_bin,
                "bench",
                "replay",
                "--from-db",
                args.real_db,
                "--mode",
                modes[0],
                "--iters",
                str(args.iters),
                "--warmup",
                str(args.warmup),
                "--out",
                str(real_out),
            ]
            print(f"Replaying real recorded DB: {args.real_db}...")
            ext_rss_kib, _, _ = run_cmd_capture_rss(real_cmd)
            with open(real_out, "r", encoding="utf-8") as fh:
                real_db_replay = json.load(fh)
            real_db_replay["external_peak_rss_kib"] = ext_rss_kib

    summary = {
        "corpus": args.corpus,
        **corpus_identity,
        "sample_corpus": args.sample_corpus,
        "modes": modes,
        "iters": args.iters,
        "warmup": args.warmup,
        "metadata": metadata,
        "runs": runs,
    }
    if real_db_replay is not None:
        summary["real_db_replay"] = real_db_replay

    Path(args.out_json).parent.mkdir(parents=True, exist_ok=True)
    with open(args.out_json, "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=2)
        fh.write("\n")

    write_buckets_csv(args.out_buckets_csv, runs)
    write_attribution_csv(args.out_attribution_csv, runs)
    print(f"Wrote {args.out_json}, {args.out_buckets_csv}, {args.out_attribution_csv}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
