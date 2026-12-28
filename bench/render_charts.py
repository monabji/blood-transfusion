#!/usr/bin/env python3
"""Pure-Python SVG chart renderer for TRANSFUSION Phase 5 benchmarks.

Zero external dependencies (Python 3 stdlib only). Reads benchmark JSON/CSV
artifacts and renders five publication-grade, GitHub-friendly SVG charts:
  - latency_comparison.svg
  - cache_integrity.svg
  - agent_ab_eval.svg
  - pass_attribution.svg
  - growth_cold_warm.svg
"""

from __future__ import annotations

import argparse
import csv
import json
import math
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple
from xml.sax.saxutils import escape

# Ordered payload buckets (smallest -> largest)
BUCKET_ORDER = [
    "10kb-25kb",
    "25kb-100kb",
    "100kb-250kb",
    "250kb-500kb",
    "500kb-1mb",
    "1mb-2mb",
]
BUCKET_LABELS = {
    "10kb-25kb": "10–25 KiB",
    "25kb-100kb": "25–100 KiB",
    "100kb-250kb": "100–250 KiB",
    "250kb-500kb": "250–500 KiB",
    "500kb-1mb": "500 KiB–1 MiB",
    "1mb-2mb": "1–2 MiB",
}
TARGET_1MS_BUCKETS = ("10kb-25kb", "25kb-100kb", "100kb-250kb")

FONT_STACK = "system-ui, -apple-system, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif"
MONO_STACK = "ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace"

# High-contrast GitHub-friendly light palette
C_BG = "#ffffff"
C_PANEL = "#f8fafc"
C_BORDER = "#e2e8f0"
C_GRID = "#e2e8f0"
C_AXIS = "#94a3b8"
C_TEXT = "#0f172a"
C_MUTED = "#475569"
C_SUBTLE = "#64748b"

ENGINE_COLORS = {
    "blood": "#dc2626",   # crimson
    "node": "#0284c7",    # sky blue
    "python": "#d97706",  # amber
}
ENGINE_LABELS = {
    "blood": "Blood",
    "node": "Node.js",
    "python": "Python",
}

MODE_COLORS = {
    "passthrough": "#64748b",
    "safe": "#0d9488",
    "balanced": "#2563eb",
    "aggressive": "#7c3aed",
}
MODE_LABELS = {
    "passthrough": "Passthrough",
    "safe": "Safe",
    "balanced": "Balanced",
    "aggressive": "Aggressive",
}

PASS_DEFS = [
    ("logs", "Logs", "#2563eb"),
    ("dedup", "Dedup/Diff", "#0d9488"),
    ("junk", "Junk Guard", "#d97706"),
    ("slicer", "Query Slicer", "#dc2626"),
    ("tools", "Tool Minifier", "#7c3aed"),
    ("system", "System", "#db2777"),
]


def esc(val: Any) -> str:
    return escape(str(val), {'"': "&quot;", "'": "&apos;"})


def safe_float(val: Any, default: Optional[float] = 0.0) -> Optional[float]:
    if val is None or val == "":
        return default
    try:
        out = float(val)
        if math.isnan(out) or math.isinf(out):
            return default
        return out
    except (ValueError, TypeError):
        return default


def safe_int(val: Any, default: int = 0) -> int:
    f = safe_float(val, None)
    if f is None:
        return default
    return int(round(f))


def fmt_num(n: Any, digits: int = 0) -> str:
    f = safe_float(n, None)
    if f is None:
        return "n/a"
    if digits == 0:
        return f"{int(round(f)):,}"
    return f"{f:,.{digits}f}"


def fmt_us(us: Any) -> str:
    val = safe_float(us, None)
    if val is None:
        return "n/a"
    if val >= 100_000:
        return f"{val / 1000.0:.0f} ms"
    if val >= 10_000:
        return f"{val / 1000.0:.1f} ms"
    if val >= 1_000:
        return f"{val / 1000.0:.2f} ms"
    return f"{int(round(val)):,} µs"


def fmt_bytes_short(b: Any) -> str:
    n = safe_float(b, None)
    if n is None:
        return "n/a"
    if n >= 1_073_741_824:
        return f"{n / 1_073_741_824.0:.2f} GiB"
    if n >= 1_048_576:
        return f"{n / 1_048_576.0:.2f} MiB"
    if n >= 1_024:
        return f"{n / 1_024.0:.1f} KiB"
    return f"{int(round(n))} B"


def _rss_with_source(entry: Dict[str, Any]) -> Tuple[Optional[float], str]:
    explicit = entry.get("rss_source")
    if entry.get("peak_rss_kib") is not None:
        val = safe_float(entry.get("peak_rss_kib"), None)
        if val is not None:
            return val / 1024.0, str(explicit) if explicit else "VmHWM"
    if entry.get("external_peak_rss_kib") is not None:
        val = safe_float(entry.get("external_peak_rss_kib"), None)
        if val is not None:
            return val / 1024.0, str(explicit) if explicit else "ru_maxrss"
    return None, "n/a"


def svg_header(width: int, height: int, title: str, desc: str) -> List[str]:
    return [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
        f'width="{width}" height="{height}" role="img" '
        f'aria-label="{esc(title)}" font-family="{esc(FONT_STACK)}">',
        f"<title>{esc(title)}</title>",
        f"<desc>{esc(desc)}</desc>",
        f'<rect x="0" y="0" width="{width}" height="{height}" rx="12" fill="{C_BG}" stroke="{C_BORDER}" stroke-width="1"/>',
    ]


def svg_text(
    x: float,
    y: float,
    text: str,
    size: int = 12,
    fill: str = C_TEXT,
    weight: str = "400",
    anchor: str = "start",
    mono: bool = False,
) -> str:
    fam = f' font-family="{esc(MONO_STACK)}"' if mono else ""
    return (
        f'<text x="{x:.1f}" y="{y:.1f}" font-size="{size}" font-weight="{weight}" '
        f'fill="{fill}" text-anchor="{anchor}"{fam}>{esc(text)}</text>'
    )


def load_json_optional(path: Path) -> Optional[Dict[str, Any]]:
    if not path.exists():
        return None
    try:
        with path.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, json.JSONDecodeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def load_csv_optional(path: Path) -> List[Dict[str, str]]:
    if not path.exists():
        return []
    try:
        with path.open("r", encoding="utf-8", newline="") as fh:
            return list(csv.DictReader(fh))
    except (OSError, csv.Error):
        return []


def _power_note_from_meta(meta: Dict[str, Any]) -> str:
    parts: List[str] = []
    for k, label in (
        ("power_profile", "power profile"),
        ("cpu_governor", "governor"),
        ("governor", "governor"),
    ):
        v = meta.get(k)
        if v:
            parts.append(f"{label}={v}")
    freq = meta.get("cpu_freq_ghz")
    if freq:
        parts.append(f"{freq} GHz")
    elif meta.get("cpu_mhz"):
        mhz = safe_float(meta.get("cpu_mhz"), None)
        if mhz is not None:
            parts.append(f"{mhz / 1000.0:.2f} GHz")
    if parts:
        return " | Power state: " + ", ".join(parts)
    return " | Power state: not recorded in bench1 metadata"


def _render_placeholder(title: str, subtitle: str, out_path: Path) -> None:
    w, h = 960, 260
    lines = svg_header(w, h, title, subtitle)
    lines.append(svg_text(40, 56, title, size=20, weight="700"))
    lines.append(f'<rect x="40" y="84" width="{w - 80}" height="128" rx="8" fill="{C_PANEL}" stroke="{C_BORDER}" stroke-dasharray="6,4"/>')
    lines.append(svg_text(w / 2, 144, subtitle, size=14, fill=C_MUTED, anchor="middle"))
    lines.append(svg_text(w / 2, 170, "Run the corresponding benchmark script and re-run bench/render_charts.py.", size=12, fill=C_SUBTLE, anchor="middle"))
    lines.append("</svg>")
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# Chart 1: Latency, Peak RSS & Binary/Runtime Footprint
# ---------------------------------------------------------------------------
def render_latency_comparison(
    bench1: Optional[Dict[str, Any]],
    buckets_csv: List[Dict[str, str]],
    out_path: Path,
) -> None:
    if not bench1 or not buckets_csv:
        _render_placeholder(
            "Benchmark 1: Latency, RSS & Footprint",
            "Missing bench1_microbench.json or bench1_latency_by_bucket.csv",
            out_path,
        )
        return

    meta = bench1.get("metadata") if isinstance(bench1.get("metadata"), dict) else {}
    runs = bench1.get("runs") if isinstance(bench1.get("runs"), dict) else {}
    mode = "balanced" if "balanced" in runs else next(iter(runs.keys()), "")
    if not mode or not isinstance(runs.get(mode), dict):
        _render_placeholder(
            "Benchmark 1: Latency, RSS & Footprint",
            "No runnable mode entries found in bench1_microbench.json",
            out_path,
        )
        return

    w, h = 1120, 636
    scope = "session_replay"

    # Gather bucket rows for the chosen mode and scope
    bkt_data: Dict[str, Dict[str, Dict[str, float]]] = {}
    for row in buckets_csv:
        if row.get("mode") == mode and row.get("scope") == scope:
            bkt = row.get("size_bucket", "")
            eng = row.get("engine", "")
            p50 = safe_float(row.get("p50_us"), None)
            p95 = safe_float(row.get("p95_us"), None)
            p99 = safe_float(row.get("p99_us"), None)
            if not bkt or not eng or p50 is None or p95 is None or p99 is None:
                continue
            bkt_data.setdefault(bkt, {})[eng] = {
                "p50": p50,
                "p95": p95,
                "p99": p99,
            }

    present_buckets = [b for b in BUCKET_ORDER if b in bkt_data]
    engines = [e for e in ("blood", "node", "python") if e in runs.get(mode, {})]
    if not present_buckets or not engines:
        _render_placeholder(
            "Benchmark 1: Latency, RSS & Footprint",
            f"No bucket/engine latency rows found for mode={mode}, scope={scope}",
            out_path,
        )
        return

    blood_run = runs.get(mode, {}).get("blood", {})
    if not isinstance(blood_run, dict):
        blood_run = {}
    corpus_n = safe_int(blood_run.get("corpus_count", 0))
    samples_n = safe_int(blood_run.get(scope, {}).get("samples", 0)) if isinstance(blood_run.get(scope), dict) else 0
    iters_n = safe_int(bench1.get("iters", 0))
    if samples_n <= 0 and corpus_n > 0 and iters_n > 0:
        samples_n = corpus_n * iters_n

    corpus_desc = f"{corpus_n:,} payloads" if corpus_n > 0 else "n/a payloads"
    if samples_n > 0:
        corpus_desc += f" · {samples_n:,} samples"

    lines = svg_header(
        w,
        h,
        "Benchmark 1: Transfusion Latency Comparison (Blood vs Node.js vs Python)",
        f"Log-scale p95 and p50 latency across payload buckets in {mode} mode, plus overall percentiles, peak RSS, and binary footprint.",
    )

    # Header (shortened title & positioned legend to prevent collision)
    lines.append(svg_text(32, 38, "Benchmark 1 — Latency, RSS & Footprint (Blood vs. Node.js vs. Python)", size=18, weight="700"))
    lines.append(
        svg_text(
            32,
            60,
            f"Corpus: {corpus_desc} ({mode} mode, {scope.replace('_', ' ')}) · Solid bars = p95 · White tick = p50 · Lower is better (log₁₀ scale)",
            size=12,
            fill=C_MUTED,
        )
    )

    # Legend (top right, clear gap from title)
    lx = w - 285
    for idx, eng in enumerate(engines):
        x0 = lx + idx * 92
        lines.append(f'<rect x="{x0}" y="26" width="12" height="12" rx="3" fill="{ENGINE_COLORS[eng]}"/>')
        lines.append(svg_text(x0 + 17, 36, ENGINE_LABELS[eng], size=12, weight="600", fill=C_TEXT))

    # Left panel: Bucket p95/p50 (log scale)
    px, py, pw, ph = 32, 82, 690, 490
    lines.append(f'<rect x="{px}" y="{py}" width="{pw}" height="{ph}" rx="8" fill="{C_PANEL}" stroke="{C_BORDER}"/>')
    lines.append(svg_text(px + 18, py + 26, f"Latency by Payload Bucket — {MODE_LABELS.get(mode, mode)} Mode (µs, log scale)", size=13, weight="700"))

    plot_x, plot_y, plot_w, plot_h = px + 68, py + 52, pw - 90, ph - 122
    all_vals = [
        v
        for b in present_buckets
        for e in engines
        if e in bkt_data[b]
        for v in (bkt_data[b][e]["p50"], bkt_data[b][e]["p95"])
        if v > 0
    ]
    if all_vals:
        min_val = min(all_vals)
        lo_exp = min(2, max(0, int(math.floor(math.log10(min_val)))))
        hi_exp = max(5, int(math.ceil(math.log10(max(all_vals) * 1.45))))
    else:
        lo_exp = 1
        hi_exp = 5

    def y_for_us(us: float) -> float:
        lv = math.log10(max(us, 10 ** lo_exp))
        frac = (lv - lo_exp) / max(1, hi_exp - lo_exp)
        return plot_y + plot_h - frac * plot_h

    # Gridlines at powers of 10
    for exp in range(lo_exp, hi_exp + 1):
        val = 10 ** exp
        yy = y_for_us(val)
        is_1ms = exp == 3
        stroke = "#ef4444" if is_1ms else C_GRID
        dash = ' stroke-dasharray="5,4"' if is_1ms else ""
        sw = "1.4" if is_1ms else "1"
        lines.append(f'<line x1="{plot_x}" y1="{yy:.1f}" x2="{plot_x + plot_w}" y2="{yy:.1f}" stroke="{stroke}" stroke-width="{sw}"{dash}/>')
        lbl = fmt_us(val)
        lines.append(svg_text(plot_x - 8, yy + 4, lbl, size=10, fill="#b91c1c" if is_1ms else C_SUBTLE, weight="600" if is_1ms else "400", anchor="end", mono=True))
        if is_1ms:
            # The axis label already says 1.00 ms; the gap left of the first bars stays clear.
            lines.append(svg_text(plot_x + 3, yy - 5, "target", size=10, fill="#b91c1c", weight="600"))

    # Grouped bars
    n_bkts = len(present_buckets)
    group_w = plot_w / max(1, n_bkts)
    bar_gap = 4
    bar_w = min(26.0, (group_w * 0.74 - bar_gap * (len(engines) - 1)) / max(1, len(engines)))
    cluster_w = len(engines) * bar_w + (len(engines) - 1) * bar_gap

    for bi, bkt in enumerate(present_buckets):
        cx = plot_x + (bi + 0.5) * group_w
        start_x = cx - cluster_w / 2.0
        for ei, eng in enumerate(engines):
            vals = bkt_data.get(bkt, {}).get(eng)
            if not vals:
                continue
            bx = start_x + ei * (bar_w + bar_gap)
            y95 = y_for_us(vals["p95"])
            bh = max(2.0, plot_y + plot_h - y95)
            lines.append(f'<rect x="{bx:.1f}" y="{y95:.1f}" width="{bar_w:.1f}" height="{bh:.1f}" rx="3" fill="{ENGINE_COLORS[eng]}"/>')
            # p50 white tick inside bar
            y50 = y_for_us(vals["p50"])
            if plot_y <= y50 <= plot_y + plot_h:
                lines.append(f'<line x1="{bx + 2:.1f}" y1="{y50:.1f}" x2="{bx + bar_w - 2:.1f}" y2="{y50:.1f}" stroke="#ffffff" stroke-width="2.2"/>')
            # Value label above p95 bar (clean units, never '2.4m'/'271u')
            if eng == "blood" or ei == len(engines) - 1:
                lbl_val = fmt_us(vals["p95"])
                # Right-align Blood labels so the taller bar beside them does not cover the text
                is_blood = eng == "blood" and len(engines) > 1
                lbl_x = bx + bar_w if is_blood else bx + bar_w / 2.0
                lines.append(svg_text(lbl_x, y95 - 5, lbl_val, size=9, fill=ENGINE_COLORS[eng], weight="600", anchor="end" if is_blood else "middle", mono=True))
        lines.append(svg_text(cx, plot_y + plot_h + 18, BUCKET_LABELS.get(bkt, bkt), size=11, fill=C_TEXT, weight="500", anchor="middle"))

    # X-axis baseline
    lines.append(f'<line x1="{plot_x}" y1="{plot_y + plot_h}" x2="{plot_x + plot_w}" y2="{plot_y + plot_h}" stroke="{C_AXIS}" stroke-width="1"/>')

    # Dynamic < 1ms check across every named target bucket
    bkt_notes: List[str] = []
    any_exceed = False
    for bkt in TARGET_1MS_BUCKETS:
        bval = bkt_data.get(bkt, {}).get("blood", {}).get("p95")
        blbl = BUCKET_LABELS.get(bkt, bkt)
        if bval is None:
            bkt_notes.append(f"{blbl}: n/a")
        elif bval > 1000.0:
            any_exceed = True
            bkt_notes.append(f"{blbl}: {fmt_us(bval)} (> 1 ms)")
        else:
            bkt_notes.append(f"{blbl}: {fmt_us(bval)} (< 1 ms)")
    lines.append(
        svg_text(
            px + 18,
            py + ph - 14,
            "Blood p95 vs 1 ms target — " + " · ".join(bkt_notes),
            size=10,
            fill="#b91c1c" if any_exceed else C_MUTED,
            weight="500" if any_exceed else "400",
        )
    )

    # Right Top Panel: Overall summary table-bar (safe & balanced p50/p95/p99)
    rx, ry, rw, rh = 740, 82, 348, 246
    lines.append(f'<rect x="{rx}" y="{ry}" width="{rw}" height="{rh}" rx="8" fill="{C_PANEL}" stroke="{C_BORDER}"/>')
    summary_hdr = f"Overall Latency ({corpus_n:,} payloads" + (f", {samples_n:,} runs)" if samples_n > 0 else ")")
    lines.append(svg_text(rx + 16, ry + 26, summary_hdr, size=13, weight="700"))
    lines.append(svg_text(rx + 16, ry + 48, "Mode / Engine", size=10, fill=C_SUBTLE, weight="600"))
    lines.append(svg_text(rx + 186, ry + 48, "p50", size=10, fill=C_SUBTLE, weight="600", anchor="end"))
    lines.append(svg_text(rx + 260, ry + 48, "p95", size=10, fill=C_SUBTLE, weight="600", anchor="end"))
    lines.append(svg_text(rx + 332, ry + 48, "p99", size=10, fill=C_SUBTLE, weight="600", anchor="end"))
    lines.append(f'<line x1="{rx + 14}" y1="{ry + 55}" x2="{rx + rw - 14}" y2="{ry + 55}" stroke="{C_GRID}"/>')

    row_y = ry + 75
    summary_modes = [m for m in ("safe", "balanced") if m in runs]
    if not summary_modes:
        summary_modes = [mode]
    for mi, m in enumerate(summary_modes):
        for eng in engines:
            eng_entry = runs[m].get(eng, {}) if isinstance(runs[m], dict) else {}
            sr = eng_entry.get(scope, {}) if isinstance(eng_entry, dict) else {}
            color = ENGINE_COLORS[eng]
            lines.append(f'<circle cx="{rx + 20}" cy="{row_y - 4}" r="4" fill="{color}"/>')
            lines.append(svg_text(rx + 30, row_y, f"{MODE_LABELS.get(m, m)} · {ENGINE_LABELS[eng]}", size=11, weight="600" if eng == "blood" else "400"))
            lines.append(svg_text(rx + 186, row_y, fmt_us(sr.get("p50_us")), size=11, fill=C_TEXT, anchor="end", mono=True))
            lines.append(svg_text(rx + 260, row_y, fmt_us(sr.get("p95_us")), size=11, fill=color if eng == "blood" else C_TEXT, weight="600" if eng == "blood" else "400", anchor="end", mono=True))
            lines.append(svg_text(rx + 332, row_y, fmt_us(sr.get("p99_us")), size=11, fill=C_MUTED, anchor="end", mono=True))
            row_y += 24
        if mi == 0 and len(summary_modes) > 1:
            lines.append(f'<line x1="{rx + 14}" y1="{row_y - 12}" x2="{rx + rw - 14}" y2="{row_y - 12}" stroke="{C_GRID}" stroke-dasharray="3,3"/>')
            row_y += 8

    # Right Bottom Panel: Peak RSS & Symmetric Binary/Runtime Footprint
    fx, fy, fw, fh = 740, 344, 348, 228
    lines.append(f'<rect x="{fx}" y="{fy}" width="{fw}" height="{fh}" rx="8" fill="{C_PANEL}" stroke="{C_BORDER}"/>')
    lines.append(svg_text(fx + 16, fy + 26, f"Peak RSS ({MODE_LABELS.get(mode, mode)}) & Runtime Size", size=13, weight="700"))

    rss_info: Dict[str, Tuple[Optional[float], str]] = {
        eng: _rss_with_source(runs[mode][eng] if isinstance(runs[mode].get(eng), dict) else {})
        for eng in engines
    }
    rss_numeric = [v for v, _ in rss_info.values() if v is not None]
    max_rss = max(rss_numeric, default=1.0)
    bar_area_x = fx + 88
    bar_area_w = fw - 178
    ry_bar = fy + 48
    rss_sources = sorted({src for _, src in rss_info.values() if src != "n/a"})
    rss_src_lbl = ", ".join(rss_sources) if rss_sources else "n/a"
    lines.append(svg_text(fx + 16, ry_bar - 4, f"Peak RSS (MiB · source: {rss_src_lbl})", size=10, fill=C_SUBTLE, weight="600"))
    ry_bar += 8
    for eng in engines:
        mib, src = rss_info[eng]
        lines.append(svg_text(fx + 16, ry_bar + 12, ENGINE_LABELS[eng], size=11, weight="600"))
        if mib is not None:
            bw = max(4.0, (mib / max(1.0, max_rss)) * bar_area_w)
            lines.append(f'<rect x="{bar_area_x}" y="{ry_bar}" width="{bw:.1f}" height="16" rx="3" fill="{ENGINE_COLORS[eng]}"/>')
            lines.append(svg_text(bar_area_x + bw + 6, ry_bar + 12, f"{mib:,.0f} MiB", size=10, fill=C_TEXT, mono=True))
        else:
            lines.append(svg_text(bar_area_x, ry_bar + 12, "n/a", size=10, fill=C_SUBTLE, mono=True))
        ry_bar += 24

    sizes = meta.get("sizes_bytes") if isinstance(meta.get("sizes_bytes"), dict) else {}
    lines.append(f'<line x1="{fx + 14}" y1="{ry_bar + 2}" x2="{fx + fw - 14}" y2="{ry_bar + 2}" stroke="{C_GRID}"/>')
    lines.append(svg_text(fx + 16, ry_bar + 20, "Binary / Runtime + Script Footprint", size=10, fill=C_SUBTLE, weight="600"))
    node_total = safe_float(sizes.get("node_bin"), 0.0) + safe_float(sizes.get("node_ref"), 0.0)
    py_total = safe_float(sizes.get("python_bin"), 0.0) + safe_float(sizes.get("python_ref"), 0.0)
    bin_items = [
        ("Blood binary", sizes.get("transfusion_bin"), ENGINE_COLORS["blood"]),
        ("Node.js runtime + ref", node_total if ("node_bin" in sizes or "node_ref" in sizes) else None, ENGINE_COLORS["node"]),
        ("Python stub + ref*", py_total if ("python_bin" in sizes or "python_ref" in sizes) else None, ENGINE_COLORS["python"]),
    ]
    sy = ry_bar + 36
    for lbl, bsz, col in bin_items:
        lines.append(f'<circle cx="{fx + 20}" cy="{sy - 3}" r="3.5" fill="{col}"/>')
        lines.append(svg_text(fx + 30, sy, lbl, size=11, fill=C_TEXT))
        lines.append(svg_text(fx + fw - 16, sy, fmt_bytes_short(bsz), size=11, fill=C_TEXT, anchor="end", mono=True))
        sy += 18
    lines.append(svg_text(fx + 16, sy + 2, "*Python binary stub + ref script (excludes libpython/stdlib)", size=9, fill=C_SUBTLE))

    # Machine & power footnote
    ram_gib_val = safe_float(meta.get("ram_total_kib"), None)
    ram_str = f"{ram_gib_val / (1024.0 * 1024.0):.1f} GiB RAM" if ram_gib_val is not None else "RAM n/a"
    foot = (
        f"Host: {meta.get('cpu_model', 'unknown')} ({meta.get('cpu_cores', '?')} cores, "
        f"{ram_str}) · {meta.get('os', '')} {meta.get('kernel', '')} ({meta.get('arch', '')})"
        + _power_note_from_meta(meta)
    )
    lines.append(svg_text(32, h - 22, foot, size=10, fill=C_SUBTLE))
    lines.append("</svg>")
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# Chart 2: Cache Integrity (Live Turn-by-Turn Hit Rate + Deterministic Breaks)
# ---------------------------------------------------------------------------
def render_growth(growth: Optional[Dict[str, Any]], out_path: Path) -> None:
    """Cold and warm turns in separate panels, because warm latency only describes a session already running."""
    title = "Benchmark 4: Growing Sessions, Cold vs Warm Turns"
    rows = [r for r in (growth or {}).get("rows", []) if isinstance(r, dict)]
    if not rows:
        _render_placeholder(title, "Missing bench4_growth.json", out_path)
        return
    sizes = list(dict.fromkeys(r["size"] for r in rows))
    binaries = [b for b in ("before", "after") if any(r["binary"] == b for r in rows)]
    by_key = {(r["phase"], r["size"], r["binary"]): r for r in rows}
    colors = {"before": C_AXIS, "after": ENGINE_COLORS["blood"]}
    labels = {"before": "Before checkpoints", "after": "With checkpoints"}

    w, h = 1120, 500
    lines = svg_header(w, h, title, "p95 and p50 compression latency by session size, with cold and warm turns in separate panels.")
    lines.append(svg_text(32, 38, "Benchmark 4 — Growing Sessions: Cold vs. Warm Turns", size=18, weight="700"))
    lines.append(svg_text(32, 60, f"{MODE_LABELS.get(str(growth.get('mode')), 'n/a')} mode · bar = p95 · white tick = p50 · lower is better (log₁₀ scale, same in both panels)", size=12, fill=C_MUTED))
    for idx, b in enumerate(binaries):
        x0 = w - 330 + idx * 160
        lines.append(f'<rect x="{x0}" y="26" width="12" height="12" rx="3" fill="{colors[b]}"/>')
        lines.append(svg_text(x0 + 17, 36, labels[b], size=12, weight="600"))

    values = [safe_float(r[k]) or 0.0 for r in rows for k in ("p50_us", "p95_us")]
    lo = math.floor(math.log10(max(1.0, min(values))))
    hi = math.ceil(math.log10(max(values) * 1.3))
    panel_w, plot_h, plot_y = 520, 270, 134
    base_y = plot_y + plot_h

    def y_for(us: float) -> float:
        return base_y - (math.log10(max(us, 10 ** lo)) - lo) / (hi - lo) * plot_h

    panels = (("cold", "Cold: first request of a session, empty caches"),
              ("warm", "Warm: later turns that resend history and append 2–14 KiB"))
    for pi, (phase, heading) in enumerate(panels):
        px = 32 + pi * (panel_w + 16)
        plot_x, plot_w = px + 68, panel_w - 84
        lines.append(f'<rect x="{px}" y="78" width="{panel_w}" height="372" rx="8" fill="{C_PANEL}" stroke="{C_BORDER}"/>')
        lines.append(svg_text(px + 18, 104, heading, size=13, weight="700"))
        for exp in range(lo, hi + 1):
            yy, target = y_for(10 ** exp), exp == 3
            dash = ' stroke-dasharray="5,4"' if target else ""
            lines.append(f'<line x1="{plot_x}" y1="{yy:.1f}" x2="{plot_x + plot_w}" y2="{yy:.1f}" stroke="{"#ef4444" if target else C_GRID}" stroke-width="1"{dash}/>')
            lines.append(svg_text(plot_x - 8, yy + 4, fmt_us(10 ** exp), size=10, fill="#b91c1c" if target else C_SUBTLE, anchor="end", mono=True))
        bar_w, gap = 32.0, 4.0
        for si, size in enumerate(sizes):
            cx = plot_x + (si + 0.5) * plot_w / len(sizes)
            left = cx - (len(binaries) * bar_w + (len(binaries) - 1) * gap) / 2
            for bi, b in enumerate(binaries):
                row = by_key.get((phase, size, b))
                if not row:
                    continue
                bx = left + bi * (bar_w + gap)
                y95, y50 = y_for(row["p95_us"]), y_for(row["p50_us"])
                lines.append(f'<rect x="{bx:.1f}" y="{y95:.1f}" width="{bar_w}" height="{base_y - y95:.1f}" rx="3" fill="{colors[b]}"/>')
                lines.append(f'<line x1="{bx + 2:.1f}" y1="{y50:.1f}" x2="{bx + bar_w - 2:.1f}" y2="{y50:.1f}" stroke="#ffffff" stroke-width="2.2"/>')
                # Labels alternate in height so neighbouring bars of similar size stay readable.
                near = b == "after" and abs(y95 - y_for(by_key.get((phase, size, "before"), row)["p95_us"])) < 12 and len(binaries) > 1
                lines.append(svg_text(bx + bar_w / 2, y95 - (17 if near else 5), fmt_us(row["p95_us"]), size=9, fill=ENGINE_COLORS["blood"] if b == "after" else C_MUTED, weight="600", anchor="middle", mono=True))
            lines.append(svg_text(cx, base_y + 18, size.replace("KiB", " KiB").replace("MiB", " MiB"), size=11, weight="500", anchor="middle"))
        lines.append(f'<line x1="{plot_x}" y1="{base_y}" x2="{plot_x + plot_w}" y2="{base_y}" stroke="{C_AXIS}" stroke-width="1"/>')
    lines.append(svg_text(32, 476, "Warm turns are not an average over all requests. First turns cost the cold time. A session dropped from memory falls back to the grey warm time.", size=11, fill=C_MUTED))
    lines.append("</svg>")
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _live_cache_rows(
    bench2: Optional[Dict[str, Any]],
    turns_csv: List[Dict[str, str]],
    anthropic_audit: Optional[Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], Optional[str]]:
    """Pick live turns and their driver, preferring the main audit unless it was offline."""

    def part_b(audit: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        section = (audit or {}).get("part_b")
        return section if isinstance(section, dict) and not section.get("skipped") else {}

    main, anthropic = part_b(bench2), part_b(anthropic_audit)
    if turns_csv and (main or not anthropic):
        return list(turns_csv), main.get("driver") or turns_csv[0].get("driver")
    rows = [
        row
        for entry in anthropic.values()
        if isinstance(entry, dict) and isinstance(entry.get("turns"), list)
        for row in entry["turns"]
        if isinstance(row, dict)
    ]
    return rows, anthropic.get("driver") if rows else None


def _restricted_tools(audit: Optional[Dict[str, Any]]) -> bool:
    """Older Claude Code audits passed --tools Read, which loads every MCP schema upfront."""
    part_b = (audit or {}).get("part_b") or {}
    setup = part_b.get("setup") or {}
    return part_b.get("driver") == "claude" and setup.get("tool_loading") != "default"


def render_cache_integrity(
    bench2: Optional[Dict[str, Any]],
    turns_csv: List[Dict[str, str]],
    anthropic_audit: Optional[Dict[str, Any]],
    out_path: Path,
) -> None:
    if not bench2 and not anthropic_audit:
        _render_placeholder(
            "Benchmark 2: Prompt-Cache Integrity Audit",
            "Missing bench2_cache_audit.json",
            out_path,
        )
        return

    w, h = 1120, 500
    part_a = (bench2 or {}).get("part_a") if isinstance((bench2 or {}).get("part_a"), dict) else {}
    part_b = (bench2 or {}).get("part_b") if isinstance((bench2 or {}).get("part_b"), dict) else {}
    live_rows, live_driver = _live_cache_rows(bench2, turns_csv, anthropic_audit)
    driver = (live_driver or "unknown driver") if live_rows else "no live run"

    det_modes_std = [m for m in ("passthrough", "safe", "balanced", "aggressive") if m in part_a and isinstance(part_a[m], dict)]
    det_modes_extra = [m for m in sorted(part_a.keys()) if m not in det_modes_std and isinstance(part_a[m], dict)]
    det_modes = det_modes_std + det_modes_extra

    total_breaks = sum(safe_int(part_a[m].get("prefix_breaks", 0)) for m in det_modes)
    total_fail_open = sum(safe_int(part_a[m].get("fail_open_count", 0)) for m in det_modes)
    total_bp = sum(safe_int(part_a[m].get("breakpoints_checked", 0)) for m in det_modes)
    max_turns_a = max((safe_int(part_a[m].get("turns", 0)) for m in det_modes), default=0)
    turns_phrase = f"{max_turns_a} Turns" if max_turns_a > 0 else "Evaluated Turns"

    if not det_modes:
        headline = "Benchmark 2 — Prompt-Cache Integrity Audit (No Part A Data)"
    elif total_breaks == 0:
        headline = f"Benchmark 2 — Prompt-Cache Integrity: Zero Prefix Breaks Across {turns_phrase}"
    else:
        break_word = "Break" if total_breaks == 1 else "Breaks"
        headline = f"Benchmark 2 — Prompt-Cache Integrity: {total_breaks} Prefix {break_word} Detected Across {turns_phrase}"

    lines = svg_header(
        w,
        h,
        headline,
        "Turn-by-turn live server-side prompt-cache hit rate and deterministic Anthropic prefix-break comparison.",
    )
    lines.append(svg_text(32, 38, headline, size=19, weight="700"))
    sub = f"Left: live server-side KV cache hit % ({driver}) · Right: deterministic Anthropic cache_control prefix breaks"
    lines.append(svg_text(32, 60, sub, size=12, fill=C_MUTED))

    # Left panel: Turn-by-turn live cache hit rate
    lx, ly, lw, lh = 32, 82, 580, 356
    lines.append(f'<rect x="{lx}" y="{ly}" width="{lw}" height="{lh}" rx="8" fill="{C_PANEL}" stroke="{C_BORDER}"/>')
    lines.append(svg_text(lx + 18, ly + 26, f"Live Server-Side Prompt-Cache Hit Rate % ({driver})", size=13, weight="700"))

    px, py, pw, ph = lx + 52, ly + 52, lw - 74, lh - 102
    by_mode: Dict[str, List[Tuple[int, float]]] = {}
    for row in live_rows:
        m = row.get("mode", "")
        t = safe_int(row.get("turn", 0))
        if not m or t <= 0:
            continue
        ai = safe_float(row.get("api_input"), 0.0) or 0.0
        cr = safe_float(row.get("api_cache_read"), 0.0) or 0.0
        cw = safe_float(row.get("api_cache_write"), 0.0) or 0.0
        denom = ai + cr + cw
        pct = (cr / denom) * 100.0 if denom > 0 else 0.0
        by_mode.setdefault(m, []).append((t, pct))

    for m in by_mode:
        by_mode[m].sort(key=lambda item: item[0])

    # Y grid 0..100
    for pct in (0, 25, 50, 75, 95, 100):
        yy = py + ph - (pct / 100.0) * ph
        is_target = pct == 95
        lines.append(
            f'<line x1="{px}" y1="{yy:.1f}" x2="{px + pw}" y2="{yy:.1f}" '
            f'stroke="{"#0d9488" if is_target else C_GRID}" stroke-width="{"1.2" if is_target else "1"}" '
            f'{"stroke-dasharray=\"4,4\"" if is_target else ""}/>'
        )
        if pct != 95:
            lines.append(svg_text(px - 8, yy + 4, f"{pct}%", size=10, fill=C_SUBTLE, anchor="end", mono=True))

    max_turn = max((t for pts in by_mode.values() for t, _ in pts), default=15)
    min_turn = 1
    for t in range(1, max_turn + 1):
        xx = px + ((t - min_turn) / max(1, max_turn - min_turn)) * pw
        if t in (1, 3, 5, 7, 8, 10, 12, 15) or t == max_turn:
            lines.append(svg_text(xx, py + ph + 16, f"T{t}", size=10, fill=C_SUBTLE, anchor="middle", mono=True))

    mode_order = [m for m in ("passthrough", "safe", "balanced", "aggressive") if m in by_mode]
    for m in mode_order:
        pts = by_mode[m]
        col = MODE_COLORS.get(m, "#334155")
        coords = []
        for t, pct in pts:
            xx = px + ((t - min_turn) / max(1, max_turn - min_turn)) * pw
            yy = py + ph - (pct / 100.0) * ph
            coords.append(f"{xx:.1f},{yy:.1f}")
        if coords:
            lines.append(f'<polyline fill="none" stroke="{col}" stroke-width="2.4" stroke-linejoin="round" points="{" ".join(coords)}"/>')
            for t, pct in pts:
                xx = px + ((t - min_turn) / max(1, max_turn - min_turn)) * pw
                yy = py + ph - (pct / 100.0) * ph
                lines.append(f'<circle cx="{xx:.1f}" cy="{yy:.1f}" r="3" fill="{col}"/>')

    # Draw 95% target label after polylines/circles, below the line on the right where hit rates above target leave room
    target_y = py + ph - 0.95 * ph
    pill_w = 58
    pill_h = 13
    pill_x = px + pw - pill_w
    pill_y = target_y + 3
    lines.append(f'<rect x="{pill_x:.1f}" y="{pill_y:.1f}" width="{pill_w:.1f}" height="{pill_h:.1f}" rx="3" fill="{C_PANEL}" fill-opacity="0.96"/>')
    lines.append(svg_text(pill_x + 4, pill_y + 9.8, "95% target", size=9, fill="#0d9488", weight="600", anchor="start"))

    if live_rows and live_driver == "claude" and _restricted_tools(
        anthropic_audit if live_rows[0].get("driver") == "claude" and not turns_csv else bench2
    ):
        cx, cy = px + pw / 2, py + ph * 0.68
        lines.append(f'<rect x="{cx - 200:.1f}" y="{cy - 22:.1f}" width="400" height="58" rx="6" fill="#fef2f2" stroke="#b91c1c"/>')
        lines.append(svg_text(cx, cy - 4, "Restricted tools, uncontrolled warmth: not for cost or savings", size=12, fill="#b91c1c", weight="700", anchor="middle"))
        lines.append(svg_text(cx, cy + 12, "This run used --tools Read, so every request carried all MCP tool", size=10.5, fill="#b91c1c", anchor="middle"))
        lines.append(svg_text(cx, cy + 26, "schemas. Modes also started with different cache warmth.", size=10.5, fill="#b91c1c", anchor="middle"))

    # Legend inside panel bottom
    lg_x = lx + 18
    for idx, m in enumerate(mode_order):
        xx = lg_x + idx * 116
        lines.append(f'<rect x="{xx}" y="{ly + lh - 22}" width="12" height="4" rx="2" fill="{MODE_COLORS.get(m, C_TEXT)}"/>')
        lines.append(svg_text(xx + 17, ly + lh - 16, MODE_LABELS.get(m, m), size=11, fill=C_TEXT, weight="600"))

    if not by_mode:
        msg = "Live audit was skipped" if part_b.get("skipped") else "Live turn CSV not available"
        lines.append(svg_text(px + pw / 2, py + ph / 2, msg, size=12, fill=C_SUBTLE, anchor="middle"))

    # Right panel: Deterministic Anthropic prefix breaks
    rx, ry, rw, rh = 632, 82, 456, 356
    lines.append(f'<rect x="{rx}" y="{ry}" width="{rw}" height="{rh}" rx="8" fill="{C_PANEL}" stroke="{C_BORDER}"/>')
    det_title = f"Deterministic {max_turns_a}-Turn Prefix Breaks (Anthropic Fixture)" if max_turns_a > 0 else "Deterministic Prefix Breaks (Anthropic Fixture)"
    lines.append(svg_text(rx + 18, ry + 26, det_title, size=13, weight="700"))
    bpx, bpy, bpw, bph = rx + 52, ry + 56, rw - 76, rh - 118

    if det_modes:
        max_breaks = max(
            [max(safe_int(part_a[m].get("prefix_breaks", 0)), safe_int(part_a[m].get("naive_prefix_breaks", 0))) for m in det_modes] or [1]
        )
        y_max = max(10, int(math.ceil(max_breaks * 1.25 / 2.0) * 2))
        for tick in range(0, y_max + 1, max(1, y_max // 5)):
            yy = bpy + bph - (tick / y_max) * bph
            lines.append(f'<line x1="{bpx}" y1="{yy:.1f}" x2="{bpx + bpw}" y2="{yy:.1f}" stroke="{C_GRID}"/>')
            lines.append(svg_text(bpx - 8, yy + 4, str(tick), size=10, fill=C_SUBTLE, anchor="end", mono=True))

        gw = bpw / max(1, len(det_modes))
        bw = min(30.0, gw * 0.34)
        for idx, m in enumerate(det_modes):
            d = part_a[m]
            tf_br = safe_int(d.get("prefix_breaks", 0))
            nv_br = safe_int(d.get("naive_prefix_breaks", 0))
            cx = bpx + (idx + 0.5) * gw
            # Transfusion bar
            h_tf = max(2.0 if tf_br == 0 else 4.0, (tf_br / y_max) * bph)
            tf_color = "#0d9488" if tf_br == 0 else "#d97706"
            tf_text_color = "#0f766e" if tf_br == 0 else "#b45309"
            lines.append(f'<rect x="{cx - bw - 3:.1f}" y="{bpy + bph - h_tf:.1f}" width="{bw:.1f}" height="{h_tf:.1f}" rx="3" fill="{tf_color}"/>')
            lines.append(svg_text(cx - bw / 2 - 3, bpy + bph - h_tf - 6, str(tf_br), size=11, fill=tf_text_color, weight="700", anchor="middle", mono=True))
            # Naive stateless bar
            h_nv = max(2.0 if nv_br == 0 else 4.0, (nv_br / y_max) * bph)
            lines.append(f'<rect x="{cx + 3:.1f}" y="{bpy + bph - h_nv:.1f}" width="{bw:.1f}" height="{h_nv:.1f}" rx="3" fill="#ef4444"/>')
            lines.append(svg_text(cx + bw / 2 + 3, bpy + bph - h_nv - 6, str(nv_br), size=11, fill="#b91c1c", weight="700", anchor="middle", mono=True))
            lines.append(svg_text(cx, bpy + bph + 16, MODE_LABELS.get(m, m), size=11, fill=C_TEXT, weight="500", anchor="middle"))
    else:
        lines.append(svg_text(bpx + bpw / 2, bpy + bph / 2, "Part A data not available", size=12, fill=C_SUBTLE, anchor="middle"))

    lines.append(f'<line x1="{bpx}" y1="{bpy + bph}" x2="{bpx + bpw}" y2="{bpy + bph}" stroke="{C_AXIS}"/>')
    restart_turns = sorted({safe_int(part_a[m].get("restart_turn", 0)) for m in det_modes if part_a[m].get("restart_turn") is not None})
    restart_lbl = f"T{restart_turns[0]}" if len(restart_turns) == 1 else ("n/a" if not restart_turns else ",".join(f"T{t}" for t in restart_turns))
    tf_legend_color = "#0d9488" if total_breaks == 0 else "#d97706"
    lines.append(f'<rect x="{rx + 18}" y="{ry + rh - 26}" width="12" height="12" rx="2" fill="{tf_legend_color}"/>')
    lines.append(svg_text(rx + 35, ry + rh - 16, f"Transfusion (SQLite restart @ {restart_lbl})", size=11, fill=C_TEXT))
    lines.append(f'<rect x="{rx + 250}" y="{ry + rh - 26}" width="12" height="12" rx="2" fill="#ef4444"/>')
    lines.append(svg_text(rx + 267, ry + rh - 16, "Naive Stateless Proxy", size=11, fill=C_TEXT))

    # Dynamic footer with total breakpoints, prefix breaks, fail-open count, and Anthropic Part C status
    foot_parts: List[str] = []
    if det_modes:
        foot_parts.append(
            f"Breakpoints checked: {total_bp:,} total ({len(det_modes)} modes) · "
            f"Prefix breaks: {total_breaks} · Restart: {restart_lbl} · Fail-open: {total_fail_open}"
        )
    if anthropic_audit is None:
        foot_parts.append("Live Anthropic audit not present in this results directory.")
    elif isinstance(anthropic_audit.get("part_b"), dict):
        apb = anthropic_audit["part_b"]
        if apb.get("skipped", False):
            foot_parts.append("Live Anthropic audit: skipped")
        else:
            stats = []
            for m in ("passthrough", "safe", "balanced", "aggressive"):
                entry = apb.get(m)
                if not isinstance(entry, dict):
                    continue
                tot = entry.get("totals", {})
                if isinstance(tot, dict) and tot:
                    den = (safe_float(tot.get("api_input"), 0.0) or 0.0) + (safe_float(tot.get("api_cache_read"), 0.0) or 0.0) + (safe_float(tot.get("api_cache_write"), 0.0) or 0.0)
                    pct = ((safe_float(tot.get("api_cache_read"), 0.0) or 0.0) / den * 100.0) if den > 0 else 0.0
                    stats.append(f"{MODE_LABELS.get(m, m)}={pct:.1f}%")
            if stats:
                foot_parts.append("Live Anthropic hit rate: " + ", ".join(stats))
            else:
                foot_parts.append("Live Anthropic audit: present (no live totals recorded)")
    else:
        foot_parts.append("Live Anthropic audit: present (no part_b section)")

    lines.append(svg_text(32, h - 24, " · ".join(foot_parts), size=11, fill=C_SUBTLE))
    lines.append("</svg>")
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# Chart 3: Agent Quality A/B Eval
# ---------------------------------------------------------------------------
def _resolve_cost_provenance(bench3: Dict[str, Any], summary: Dict[str, Any], modes: Sequence[str]) -> str:
    top = bench3.get("cost_provenance")
    if isinstance(top, str) and top.strip():
        return top.strip()
    for m in modes:
        entry = summary.get(m)
        if isinstance(entry, dict):
            val = entry.get("cost_provenance")
            if isinstance(val, str) and val.strip():
                return val.strip()
    return "unpriced_or_free_tier"


def render_agent_ab_eval(
    bench3: Optional[Dict[str, Any]],
    out_path: Path,
) -> None:
    if not bench3 or not isinstance(bench3.get("summary"), dict) or not bench3["summary"]:
        _render_placeholder(
            "Benchmark 3: End-to-End Agent Quality A/B Eval",
            "Missing bench3_agent_eval.json",
            out_path,
        )
        return

    summary = bench3["summary"]
    modes = [m for m in ("passthrough", "safe", "balanced", "aggressive") if m in summary and isinstance(summary[m], dict)]
    if not modes:
        modes = [m for m, v in summary.items() if isinstance(v, dict)]
    if not modes:
        _render_placeholder(
            "Benchmark 3: End-to-End Agent Quality A/B Eval",
            "No valid mode summaries found in bench3_agent_eval.json",
            out_path,
        )
        return

    w, h = 1120, 520
    tasks_total = safe_int(bench3.get("tasks_total")) or max((safe_int(summary[m].get("tasks_total", 0)) for m in modes), default=0)
    tasks_eval = safe_int(bench3.get("tasks_evaluated"))
    if tasks_eval > 0 and tasks_total > 0 and tasks_eval != tasks_total:
        task_hdr = f"{tasks_eval}/{tasks_total}-Task"
    elif tasks_total > 0:
        task_hdr = f"{tasks_total}-Task"
    else:
        task_hdr = "Agent"

    cost_prov = _resolve_cost_provenance(bench3, summary, modes)
    is_proxy_priced = cost_prov == "proxy_priced"

    lines = svg_header(
        w,
        h,
        "Benchmark 3: End-to-End Agent Quality A/B Eval",
        "Comparison of Pass@1, uncached input tokens, failed edit rate, median TTFT, and list-rate equivalent USD across proxy modes.",
    )
    lines.append(svg_text(32, 38, f"Benchmark 3 — {task_hdr} End-to-End Agent A/B Eval (Accuracy, Speed & Cost)", size=20, weight="700"))
    sub_cost = (
        "Observed final-attempt USD for evaluated tasks; list-rate equivalents in footer."
        if is_proxy_priced
        else "Equiv. USD uses published list rates (Sonnet 4) for comparison; billing is unpriced / free-tier (not billed)."
    )
    lines.append(svg_text(32, 60, sub_cost, size=12, fill=C_MUTED))

    # 5 mini bar-chart cards: 3 on top row, 2 on bottom row
    cost_card = (
        ("Observed final-attempt USD", "actual_billed_usd",
         lambda d: "n/a" if (cost := safe_float(d.get("actual_billed_usd"), None)) is None else f"${cost:.4f}",
         None, "Proxy-priced usage for evaluated tasks")
        if is_proxy_priced
        else ("Equivalent USD (list-rate equiv.)", "equiv_sonnet4_usd", lambda d: f"${safe_float(d.get('equiv_sonnet4_usd'), 0.0):.3f}", None, "Claude Sonnet 4 list rates · not billed")
    )
    metrics = [
        ("Pass@1 (%)", "pass_at_1_pct", lambda d: f"{safe_float(d.get('pass_at_1_pct'), 0.0):.1f}% ({safe_int(d.get('tasks_passed'))}/{safe_int(d.get('tasks_total'))})", 100.0, "Higher is better"),
        ("Avg Uncached Input Tokens", "avg_api_input", lambda d: fmt_num(d.get("avg_api_input", 0)), None, "Lower is better"),
        ("Failed Edit Rate (%)", "failed_edit_rate_pct", lambda d: f"{safe_float(d.get('failed_edit_rate_pct'), 0.0):.1f}% ({safe_int(d.get('failed_edit_calls'))}/{safe_int(d.get('edit_calls'))})", None, "Lower is better"),
        ("Median TTFT (ms)", "median_ttft_ms", lambda d: f"{safe_float(d.get('median_ttft_ms'), 0.0):,.0f} ms", None, "Lower is better"),
        cost_card,
    ]

    card_specs = [
        (32, 82, 338, 184),
        (391, 82, 338, 184),
        (750, 82, 338, 184),
        (32, 286, 518, 180),
        (570, 286, 518, 180),
    ]

    for (title, key, lbl_fn, fixed_max, note), (cx, cy, cw, ch) in zip(metrics, card_specs):
        lines.append(f'<rect x="{cx}" y="{cy}" width="{cw}" height="{ch}" rx="8" fill="{C_PANEL}" stroke="{C_BORDER}"/>')
        lines.append(svg_text(cx + 16, cy + 26, title, size=13, weight="700"))
        lines.append(svg_text(cx + 16, cy + 43, note, size=10, fill=C_SUBTLE))

        vals = [safe_float(summary[m].get(key), 0.0) or 0.0 for m in modes]
        vmax = fixed_max if fixed_max is not None else max(vals + [1e-9]) * 1.18
        if vmax <= 0:
            vmax = 1.0

        bx0 = cx + 108
        bw_max = cw - 208
        row_y = cy + 68
        row_step = 34 if len(modes) <= 3 else 26
        for m, val in zip(modes, vals):
            col = MODE_COLORS.get(m, "#334155")
            bw = 0.0 if val <= 0 else max(4.0, (val / vmax) * bw_max)
            lines.append(svg_text(cx + 16, row_y + 13, MODE_LABELS.get(m, m), size=11, weight="600", fill=C_TEXT))
            lines.append(f'<rect x="{bx0}" y="{row_y}" width="{bw_max:.1f}" height="18" rx="4" fill="#e2e8f0" opacity="0.55"/>')
            if bw > 0:
                lines.append(f'<rect x="{bx0}" y="{row_y}" width="{bw:.1f}" height="18" rx="4" fill="{col}"/>')
            lines.append(svg_text(bx0 + bw_max + 8, row_y + 13, lbl_fn(summary[m]), size=10, fill=C_TEXT, weight="600", mono=True))
            row_y += row_step

    foot_bits: List[str] = []
    if is_proxy_priced:
        s4_parts = [f"{MODE_LABELS.get(m, m)}=${safe_float(summary[m].get('equiv_sonnet4_usd'), 0.0):.2f}" for m in modes]
        gpt_parts = [f"{MODE_LABELS.get(m, m)}=${safe_float(summary[m].get('equiv_gpt41_usd'), 0.0):.2f}" for m in modes]
        foot_bits.append(f"List-rate equiv. — Sonnet 4: {', '.join(s4_parts)}")
        foot_bits.append(f"GPT-4.1: {', '.join(gpt_parts)}")
    else:
        foot_bits.append("Actual billing: unpriced / free-tier (not billed)")
        gpt_parts = [f"{MODE_LABELS.get(m, m)}=${safe_float(summary[m].get('equiv_gpt41_usd'), 0.0):.3f}" for m in modes]
        foot_bits.append(f"GPT-4.1 list-rate equiv.: {', '.join(gpt_parts)}")
    if bench3.get("transport_excluded") is not None:
        foot_bits.append(f"transport_excluded={safe_int(bench3.get('transport_excluded'))}")
    if bench3.get("pass_at_1_planned_pct") is not None:
        pf_plan = safe_float(bench3.get("pass_at_1_planned_pct"), None)
        if pf_plan is not None:
            foot_bits.append(f"planned_pass@1={pf_plan:.1f}%")
    lines.append(svg_text(32, h - 22, "  |  ".join(foot_bits), size=10, fill=C_SUBTLE))
    lines.append("</svg>")
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# Chart 4: Per-Pass Savings Attribution
# ---------------------------------------------------------------------------
def _draw_stacked_pass_panel(
    lines: List[str],
    x: float,
    y: float,
    w: float,
    h: float,
    title: str,
    subtitle: str,
    rows: List[Tuple[str, Dict[str, float]]],
    unit_scale: float,
    unit_label: str,
) -> None:
    lines.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="8" fill="{C_PANEL}" stroke="{C_BORDER}"/>')
    lines.append(svg_text(x + 18, y + 26, title, size=13, weight="700"))
    lines.append(svg_text(x + 18, y + 44, subtitle, size=10, fill=C_SUBTLE))

    if not rows:
        lines.append(svg_text(x + w / 2, y + h / 2 + 10, "No data available", size=12, fill=C_SUBTLE, anchor="middle"))
        return

    totals = [sum(vals.get(k, 0.0) for k, _, _ in PASS_DEFS) for _, vals in rows]
    max_total = max(totals + [1.0])
    bx0 = x + 104
    bar_w_max = w - 216
    bar_h = 34
    step = min(68, (h - 90) / max(1, len(rows)))
    ry = y + 72

    for (label, vals), total in zip(rows, totals):
        lines.append(svg_text(x + 18, ry + 21, label, size=12, weight="600", fill=C_TEXT))
        lines.append(f'<rect x="{bx0}" y="{ry}" width="{bar_w_max:.1f}" height="{bar_h}" rx="5" fill="#e2e8f0" opacity="0.5"/>')
        cur_x = bx0
        for pk, _pl, pcol in PASS_DEFS:
            v = vals.get(pk, 0.0)
            if v <= 0:
                continue
            seg_w = (v / max_total) * bar_w_max
            lines.append(f'<rect x="{cur_x:.1f}" y="{ry}" width="{seg_w:.1f}" height="{bar_h}" fill="{pcol}"/>')
            pct = (v / total * 100.0) if total > 0 else 0.0
            if seg_w >= 38:
                lines.append(svg_text(cur_x + seg_w / 2.0, ry + 21, f"{pct:.0f}%", size=10, fill="#ffffff", weight="700", anchor="middle"))
            cur_x += seg_w
        lines.append(svg_text(bx0 + bar_w_max + 8, ry + 21, f"{total / unit_scale:,.1f} {unit_label}", size=11, fill=C_TEXT, weight="600", mono=True))
        ry += step

    # Small breakdown line at bottom of panel
    last_label, last_vals = rows[-1]
    last_total = sum(last_vals.get(k, 0.0) for k, _, _ in PASS_DEFS)
    if last_total > 0:
        parts = [
            f"{pl} {last_vals.get(pk, 0.0) / last_total * 100.0:.1f}%"
            for pk, pl, _ in PASS_DEFS
            if last_vals.get(pk, 0.0) > 0
        ]
        lines.append(svg_text(x + 18, y + h - 16, f"{last_label} split: " + " · ".join(parts), size=10, fill=C_MUTED))


def render_pass_attribution(
    pass_csv: List[Dict[str, str]],
    bench3: Optional[Dict[str, Any]],
    out_path: Path,
    bench1: Optional[Dict[str, Any]] = None,
) -> None:
    w, h = 1120, 400

    # Derive corpus count and original bytes dynamically (no hardcoded 500 or 134.2)
    b1_corpus_n = 0
    if isinstance(bench1, dict) and isinstance(bench1.get("runs"), dict):
        for m in ("balanced", "safe", "aggressive"):
            b_entry = bench1["runs"].get(m, {}).get("blood", {}) if isinstance(bench1["runs"].get(m), dict) else {}
            if isinstance(b_entry, dict) and b_entry.get("corpus_count"):
                b1_corpus_n = safe_int(b_entry.get("corpus_count"))
                break

    by_mode = {r["mode"]: r for r in pass_csv if r.get("engine") == "blood" and r.get("mode")}
    orig_bytes: Optional[float] = None
    for m in ("balanced", "safe", "aggressive"):
        if m in by_mode and by_mode[m].get("orig_bytes") is not None:
            orig_bytes = safe_float(by_mode[m].get("orig_bytes"), None)
            if orig_bytes is not None:
                break
    if orig_bytes is None and by_mode:
        first_row = next(iter(by_mode.values()))
        orig_bytes = safe_float(first_row.get("orig_bytes"), None)

    b1_title = f"Benchmark 1 — {b1_corpus_n:,}-Payload Corpus (Blood)" if b1_corpus_n > 0 else "Benchmark 1 — Corpus (Blood)"
    b1_sub = (
        f"Total new bytes stripped per mode ({fmt_bytes_short(orig_bytes)} original corpus)"
        if orig_bytes is not None
        else "Total new bytes stripped per mode"
    )

    lines = svg_header(
        w,
        h,
        "Bytes Stripped per Pass",
        "Contribution of each compression pass across the Benchmark 1 corpus and Benchmark 3 live agent eval.",
    )
    lines.append(svg_text(32, 38, "Bytes Stripped per Pass — Where the Payload Reduction Comes From", size=20, weight="700"))
    lines.append(svg_text(32, 60, "New bytes removed by each pure compression pass, not tokens or dollars (excludes bytes replayed from the prefix cache)", size=12, fill=C_MUTED))

    # Legend strip
    lx = 32
    for _pk, pl, pcol in PASS_DEFS:
        lines.append(f'<rect x="{lx}" y="76" width="12" height="12" rx="3" fill="{pcol}"/>')
        lines.append(svg_text(lx + 18, 86, pl, size=11, weight="600", fill=C_TEXT))
        lx += 116 if len(pl) > 8 else 88

    # Benchmark 1 Blood rows
    b1_rows: List[Tuple[str, Dict[str, float]]] = []
    for m in ("balanced", "aggressive"):
        r = by_mode.get(m)
        if not r:
            continue
        b1_rows.append(
            (
                MODE_LABELS.get(m, m),
                {
                    "logs": safe_float(r.get("logs_bytes"), 0.0) or 0.0,
                    "dedup": safe_float(r.get("dedup_bytes"), 0.0) or 0.0,
                    "junk": safe_float(r.get("junk_bytes"), 0.0) or 0.0,
                    "slicer": safe_float(r.get("slicer_bytes"), 0.0) or 0.0,
                    "tools": safe_float(r.get("tools_bytes"), 0.0) or 0.0,
                    "system": safe_float(r.get("system_bytes"), 0.0) or 0.0,
                },
            )
        )

    _draw_stacked_pass_panel(
        lines,
        32,
        102,
        516,
        252,
        b1_title,
        b1_sub,
        b1_rows,
        1_048_576.0,
        "MiB",
    )

    # Benchmark 3 rows
    b3_rows: List[Tuple[str, Dict[str, float]]] = []
    summary = bench3.get("summary", {}) if isinstance(bench3, dict) and isinstance(bench3.get("summary"), dict) else {}
    for m in ("safe", "balanced", "aggressive"):
        s = summary.get(m)
        if not isinstance(s, dict):
            continue
        b3_rows.append(
            (
                MODE_LABELS.get(m, m),
                {
                    "logs": safe_float(s.get("total_saved_logs_bytes"), 0.0) or 0.0,
                    "dedup": safe_float(s.get("total_saved_dedup_bytes"), 0.0) or 0.0,
                    "junk": safe_float(s.get("total_saved_junk_bytes"), 0.0) or 0.0,
                    "slicer": safe_float(s.get("total_saved_slicer_bytes"), 0.0) or 0.0,
                    "tools": safe_float(s.get("total_saved_tools_bytes"), 0.0) or 0.0,
                    "system": safe_float(
                        s.get("total_saved_system_bytes", s.get("saved_system_bytes")), 0.0
                    )
                    or 0.0,
                },
            )
        )

    _draw_stacked_pass_panel(
        lines,
        572,
        102,
        516,
        252,
        "Benchmark 3 — Live Agent Eval",
        "Total new bytes stripped across all evaluated task runs",
        b3_rows,
        1_024.0,
        "KiB",
    )

    lines.append(
        svg_text(
            32,
            h - 20,
            "Note: Safe mode runs Passes 1–3; Balanced adds Pass 4 (Query Slicer); Aggressive adds Pass 5 (Tool Minifier).",
            size=10,
            fill=C_SUBTLE,
        )
    )
    lines.append("</svg>")
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Render Phase 5 SVG benchmark charts (stdlib only).")
    p.add_argument("--results-dir", default="bench/results")
    p.add_argument("--out-dir", default="bench/charts")
    p.add_argument("--bench3-json", default=None, help="Optional override path for bench3_agent_eval.json")
    p.add_argument("--anthropic-audit", default=None, help="Optional path for live Anthropic bench2 audit JSON")
    return p.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)
    res_dir = Path(args.results_dir)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    bench1 = load_json_optional(res_dir / "bench1_microbench.json")
    buckets_csv = load_csv_optional(res_dir / "bench1_latency_by_bucket.csv")
    pass_csv = load_csv_optional(res_dir / "bench1_pass_attribution.csv")
    bench2 = load_json_optional(res_dir / "bench2_cache_audit.json")
    turns_csv = load_csv_optional(res_dir / "bench2_cache_turns.csv")

    b3_path = Path(args.bench3_json) if args.bench3_json else (res_dir / "bench3_agent_eval.json")
    bench3 = load_json_optional(b3_path)

    anth_path = Path(args.anthropic_audit) if args.anthropic_audit else (res_dir / "bench2_cache_audit_anthropic.json")
    anthropic_audit = load_json_optional(anth_path)

    render_latency_comparison(bench1, buckets_csv, out_dir / "latency_comparison.svg")
    render_cache_integrity(bench2, turns_csv, anthropic_audit, out_dir / "cache_integrity.svg")
    render_agent_ab_eval(bench3, out_dir / "agent_ab_eval.svg")
    render_pass_attribution(pass_csv, bench3, out_dir / "pass_attribution.svg", bench1=bench1)

    render_growth(load_json_optional(res_dir / "bench4_growth.json"), out_dir / "growth_cold_warm.svg")

    print(f"Wrote 5 SVG charts to {out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
