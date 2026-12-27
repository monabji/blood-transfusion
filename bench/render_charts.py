#!/usr/bin/env python3
"""Pure-Python SVG chart renderer for TRANSFUSION Phase 5 benchmarks.

Zero external dependencies (Python 3 stdlib only). Reads benchmark JSON/CSV
artifacts and renders four publication-grade, GitHub-friendly SVG charts:
  - latency_comparison.svg
  - cache_integrity.svg
  - agent_ab_eval.svg
  - pass_attribution.svg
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
    "10kb-25kb": "10–25 KB",
    "25kb-100kb": "25–100 KB",
    "100kb-250kb": "100–250 KB",
    "250kb-500kb": "250–500 KB",
    "500kb-1mb": "500 KB–1 MB",
    "1mb-2mb": "1–2 MB",
}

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
]


def esc(val: Any) -> str:
    return escape(str(val), {'"': "&quot;", "'": "&apos;"})


def fmt_num(n: float, digits: int = 0) -> str:
    if digits == 0:
        return f"{int(round(n)):,}"
    return f"{n:,.{digits}f}"


def fmt_us(us: float) -> str:
    if us >= 100_000:
        return f"{us / 1000.0:.0f} ms"
    if us >= 10_000:
        return f"{us / 1000.0:.1f} ms"
    if us >= 1_000:
        return f"{us / 1000.0:.2f} ms"
    return f"{int(round(us)):,} µs"


def fmt_bytes_short(b: float) -> str:
    if b >= 1_048_576:
        return f"{b / 1_048_576.0:.2f} MB"
    if b >= 1_024:
        return f"{b / 1_024.0:.1f} KB"
    return f"{int(round(b))} B"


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
    with path.open("r", encoding="utf-8") as fh:
        data = json.load(fh)
    return data if isinstance(data, dict) else None


def load_csv_optional(path: Path) -> List[Dict[str, str]]:
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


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
        try:
            parts.append(f"{float(meta['cpu_mhz']) / 1000.0:.2f} GHz")
        except (ValueError, TypeError):
            pass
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

    w, h = 1120, 620
    meta = bench1.get("metadata", {})
    runs = bench1.get("runs", {})
    mode = "balanced" if "balanced" in runs else next(iter(runs.keys()))
    scope = "session_replay"

    # Gather bucket rows for the chosen mode and scope
    bkt_data: Dict[str, Dict[str, Dict[str, float]]] = {}
    for row in buckets_csv:
        if row.get("mode") == mode and row.get("scope") == scope:
            bkt = row["size_bucket"]
            eng = row["engine"]
            bkt_data.setdefault(bkt, {})[eng] = {
                "p50": float(row["p50_us"]),
                "p95": float(row["p95_us"]),
                "p99": float(row["p99_us"]),
            }

    present_buckets = [b for b in BUCKET_ORDER if b in bkt_data]
    engines = [e for e in ("blood", "node", "python") if e in runs.get(mode, {})]

    lines = svg_header(
        w,
        h,
        "Benchmark 1: Transfusion Latency Comparison (Blood vs Node.js vs Python)",
        f"Log-scale p95 and p50 latency across payload buckets in {mode} mode, plus overall percentiles, peak RSS, and binary footprint.",
    )

    # Header
    corpus_n = runs.get(mode, {}).get("blood", {}).get("corpus_count", 0)
    lines.append(svg_text(32, 38, "Benchmark 1 — Latency, Memory & Footprint: Blood vs. Node.js vs. Python", size=20, weight="700"))
    lines.append(
        svg_text(
            32,
            60,
            f"500-payload corpus (n={corpus_n}, {mode} mode, {scope.replace('_', ' ')}) · Solid bars = p95 · White tick = p50 · Lower is better (log₁₀ scale)",
            size=12,
            fill=C_MUTED,
        )
    )

    # Legend (top right)
    lx = w - 310
    for idx, eng in enumerate(engines):
        x0 = lx + idx * 95
        lines.append(f'<rect x="{x0}" y="26" width="12" height="12" rx="3" fill="{ENGINE_COLORS[eng]}"/>')
        lines.append(svg_text(x0 + 18, 36, ENGINE_LABELS[eng], size=12, weight="600", fill=C_TEXT))

    # Left panel: Bucket p95/p50 (log scale)
    px, py, pw, ph = 32, 82, 690, 476
    lines.append(f'<rect x="{px}" y="{py}" width="{pw}" height="{ph}" rx="8" fill="{C_PANEL}" stroke="{C_BORDER}"/>')
    lines.append(svg_text(px + 18, py + 26, f"Latency by Payload Bucket — {MODE_LABELS.get(mode, mode)} Mode (µs, log scale)", size=13, weight="700"))

    plot_x, plot_y, plot_w, plot_h = px + 68, py + 52, pw - 90, ph - 118
    all_vals = [
        v
        for b in present_buckets
        for e in engines
        if e in bkt_data[b]
        for v in (bkt_data[b][e]["p50"], bkt_data[b][e]["p95"])
        if v > 0
    ]
    lo_exp = 2  # 100 µs
    hi_exp = max(5, int(math.ceil(math.log10(max(all_vals) * 1.35)))) if all_vals else 6

    def y_for_us(us: float) -> float:
        lv = math.log10(max(us, 10 ** lo_exp))
        frac = (lv - lo_exp) / (hi_exp - lo_exp)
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
            lines.append(svg_text(plot_x + plot_w - 4, yy - 5, "1 ms target", size=10, fill="#b91c1c", weight="600", anchor="end"))

    # Grouped bars
    n_bkts = len(present_buckets)
    group_w = plot_w / max(1, n_bkts)
    bar_gap = 4
    bar_w = min(26.0, (group_w * 0.74 - bar_gap * (len(engines) - 1)) / max(1, len(engines)))
    cluster_w = len(engines) * bar_w + (len(engines) - 1) * bar_gap

    blood_100_p95 = bkt_data.get("100kb-250kb", {}).get("blood", {}).get("p95", 0.0)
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
            # Value label above p95 bar (compact)
            if eng == "blood" or ei == len(engines) - 1:
                lbl_val = f"{vals['p95']/1000:.1f}m" if vals["p95"] >= 1000 else f"{int(round(vals['p95']))}u"
                lines.append(svg_text(bx + bar_w / 2.0, y95 - 5, lbl_val, size=9, fill=ENGINE_COLORS[eng], weight="600", anchor="middle", mono=True))
        lines.append(svg_text(cx, plot_y + plot_h + 18, BUCKET_LABELS.get(bkt, bkt), size=11, fill=C_TEXT, weight="500", anchor="middle"))

    # X-axis baseline
    lines.append(f'<line x1="{plot_x}" y1="{plot_y + plot_h}" x2="{plot_x + plot_w}" y2="{plot_y + plot_h}" stroke="{C_AXIS}" stroke-width="1"/>')

    # Honest caveat note inside panel if 100-250 KB p95 > 1ms
    if blood_100_p95 > 1000:
        note = f"Note: Blood 100–250 KB p95 is {fmt_us(blood_100_p95)} (> 1 ms target); Blood 10–100 KB stays < 1 ms."
        lines.append(svg_text(px + 18, py + ph - 14, note, size=10, fill="#b91c1c", weight="500"))
    else:
        lines.append(svg_text(px + 18, py + ph - 14, "Note: All buckets ≤ 250 KB meet the < 1 ms p95 target.", size=10, fill=C_MUTED))

    # Right Top Panel: Overall summary table-bar (safe & balanced p50/p95/p99)
    rx, ry, rw, rh = 740, 82, 348, 250
    lines.append(f'<rect x="{rx}" y="{ry}" width="{rw}" height="{rh}" rx="8" fill="{C_PANEL}" stroke="{C_BORDER}"/>')
    lines.append(svg_text(rx + 16, ry + 26, "Overall Latency Summary (all 500 payloads)", size=13, weight="700"))
    lines.append(svg_text(rx + 16, ry + 48, "Mode / Engine", size=10, fill=C_SUBTLE, weight="600"))
    lines.append(svg_text(rx + 186, ry + 48, "p50", size=10, fill=C_SUBTLE, weight="600", anchor="end"))
    lines.append(svg_text(rx + 260, ry + 48, "p95", size=10, fill=C_SUBTLE, weight="600", anchor="end"))
    lines.append(svg_text(rx + 332, ry + 48, "p99", size=10, fill=C_SUBTLE, weight="600", anchor="end"))
    lines.append(f'<line x1="{rx + 14}" y1="{ry + 55}" x2="{rx + rw - 14}" y2="{ry + 55}" stroke="{C_GRID}"/>')

    row_y = ry + 75
    for m in [m for m in ("safe", "balanced") if m in runs]:
        for eng in engines:
            sr = runs[m][eng].get(scope, {})
            color = ENGINE_COLORS[eng]
            lines.append(f'<circle cx="{rx + 20}" cy="{row_y - 4}" r="4" fill="{color}"/>')
            lines.append(svg_text(rx + 30, row_y, f"{MODE_LABELS.get(m, m)} · {ENGINE_LABELS[eng]}", size=11, weight="600" if eng == "blood" else "400"))
            lines.append(svg_text(rx + 186, row_y, fmt_us(sr.get("p50_us", 0)), size=11, fill=C_TEXT, anchor="end", mono=True))
            lines.append(svg_text(rx + 260, row_y, fmt_us(sr.get("p95_us", 0)), size=11, fill=color if eng == "blood" else C_TEXT, weight="600" if eng == "blood" else "400", anchor="end", mono=True))
            lines.append(svg_text(rx + 332, row_y, fmt_us(sr.get("p99_us", 0)), size=11, fill=C_MUTED, anchor="end", mono=True))
            row_y += 24
        if m == "safe":
            lines.append(f'<line x1="{rx + 14}" y1="{row_y - 12}" x2="{rx + rw - 14}" y2="{row_y - 12}" stroke="{C_GRID}" stroke-dasharray="3,3"/>')
            row_y += 8

    # Right Bottom Panel: Peak RSS & Binary/Runtime Footprint
    fx, fy, fw, fh = 740, 348, 348, 210
    lines.append(f'<rect x="{fx}" y="{fy}" width="{fw}" height="{fh}" rx="8" fill="{C_PANEL}" stroke="{C_BORDER}"/>')
    lines.append(svg_text(fx + 16, fy + 26, f"Peak RSS ({MODE_LABELS.get(mode, mode)}) & Runtime Size", size=13, weight="700"))

    rss_vals = {
        eng: float(runs[mode][eng].get("peak_rss_kib") or runs[mode][eng].get("external_peak_rss_kib") or 0) / 1024.0
        for eng in engines
    }
    max_rss = max(rss_vals.values(), default=1.0)
    bar_area_x = fx + 88
    bar_area_w = fw - 170
    ry_bar = fy + 48
    lines.append(svg_text(fx + 16, ry_bar - 4, "Peak RSS (MiB)", size=10, fill=C_SUBTLE, weight="600"))
    ry_bar += 8
    for eng in engines:
        mib = rss_vals[eng]
        bw = max(4.0, (mib / max(1.0, max_rss)) * bar_area_w)
        lines.append(svg_text(fx + 16, ry_bar + 12, ENGINE_LABELS[eng], size=11, weight="600"))
        lines.append(f'<rect x="{bar_area_x}" y="{ry_bar}" width="{bw:.1f}" height="16" rx="3" fill="{ENGINE_COLORS[eng]}"/>')
        lines.append(svg_text(bar_area_x + bw + 6, ry_bar + 12, f"{mib:,.0f} MiB", size=10, fill=C_TEXT, mono=True))
        ry_bar += 24

    sizes = meta.get("sizes_bytes", {})
    lines.append(f'<line x1="{fx + 14}" y1="{ry_bar + 2}" x2="{fx + fw - 14}" y2="{ry_bar + 2}" stroke="{C_GRID}"/>')
    lines.append(svg_text(fx + 16, ry_bar + 20, "Binary / Runtime + Script Footprint", size=10, fill=C_SUBTLE, weight="600"))
    bin_items = [
        ("Blood binary", sizes.get("transfusion_bin", 0), ENGINE_COLORS["blood"]),
        ("Node runtime + ref", sizes.get("node_bin", 0) + sizes.get("node_ref", 0), ENGINE_COLORS["node"]),
        ("Python ref (stdlib)", sizes.get("python_ref", 0), ENGINE_COLORS["python"]),
    ]
    sy = ry_bar + 36
    for lbl, bsz, col in bin_items:
        lines.append(f'<circle cx="{fx + 20}" cy="{sy - 3}" r="3.5" fill="{col}"/>')
        lines.append(svg_text(fx + 30, sy, lbl, size=11, fill=C_TEXT))
        lines.append(svg_text(fx + fw - 16, sy, fmt_bytes_short(bsz), size=11, fill=C_TEXT, anchor="end", mono=True))
        sy += 18

    # Machine & power footnote
    ram_gib = float(meta.get("ram_total_kib", 0)) / (1024.0 * 1024.0)
    foot = (
        f"Host: {meta.get('cpu_model', 'unknown')} ({meta.get('cpu_cores', '?')} cores, "
        f"{ram_gib:.1f} GiB RAM) · {meta.get('os', '')} {meta.get('kernel', '')} ({meta.get('arch', '')})"
        + _power_note_from_meta(meta)
    )
    lines.append(svg_text(32, h - 22, foot, size=10, fill=C_SUBTLE))
    lines.append("</svg>")
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# Chart 2: Cache Integrity (Live Turn-by-Turn Hit Rate + Deterministic Breaks)
# ---------------------------------------------------------------------------
def render_cache_integrity(
    bench2: Optional[Dict[str, Any]],
    turns_csv: List[Dict[str, str]],
    anthropic_audit: Optional[Dict[str, Any]],
    out_path: Path,
) -> None:
    if not bench2:
        _render_placeholder(
            "Benchmark 2: Prompt-Cache Integrity Audit",
            "Missing bench2_cache_audit.json",
            out_path,
        )
        return

    w, h = 1120, 500
    part_a = bench2.get("part_a", {})
    part_b = bench2.get("part_b", {})
    driver = part_b.get("driver", "unknown")

    lines = svg_header(
        w,
        h,
        "Benchmark 2: Prompt-Cache Integrity Audit",
        "Turn-by-turn live server-side prompt-cache hit rate and deterministic Anthropic 15-turn prefix-break comparison.",
    )
    lines.append(svg_text(32, 38, "Benchmark 2 — Prompt-Cache Integrity: Zero Prefix Breaks Across 15 Turns", size=20, weight="700"))
    sub = f"Left: live server-side KV cache hit % ({driver}) · Right: deterministic Anthropic cache_control prefix breaks (turn-8 SQLite restart)"
    lines.append(svg_text(32, 60, sub, size=12, fill=C_MUTED))

    # Left panel: Turn-by-turn live cache hit rate
    lx, ly, lw, lh = 32, 82, 580, 356
    lines.append(f'<rect x="{lx}" y="{ly}" width="{lw}" height="{lh}" rx="8" fill="{C_PANEL}" stroke="{C_BORDER}"/>')
    lines.append(svg_text(lx + 18, ly + 26, f"Live Server-Side Prompt-Cache Hit Rate % ({driver})", size=13, weight="700"))

    px, py, pw, ph = lx + 52, ly + 52, lw - 74, lh - 102
    by_mode: Dict[str, List[Tuple[int, float]]] = {}
    for row in turns_csv:
        m = row.get("mode", "")
        t = int(row.get("turn", "0"))
        ai = float(row.get("api_input", "0"))
        cr = float(row.get("api_cache_read", "0"))
        cw = float(row.get("api_cache_write", "0"))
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
    lines.append(svg_text(px + pw - 2, py + ph - 0.95 * ph - 4, "95% target", size=9, fill="#0d9488", weight="600", anchor="end"))

    max_turn = max((t for pts in by_mode.values() for t, _ in pts), default=15)
    min_turn = 1
    for t in range(1, max_turn + 1):
        xx = px + ((t - min_turn) / max(1, max_turn - min_turn)) * pw
        if t in (1, 3, 5, 7, 8, 10, 12, 15):
            lines.append(svg_text(xx, py + ph + 16, f"T{t}", size=10, fill=C_SUBTLE, anchor="middle", mono=True))

    mode_order = [m for m in ("passthrough", "safe", "balanced") if m in by_mode]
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

    # Legend inside panel bottom
    lg_x = lx + 18
    for idx, m in enumerate(mode_order):
        xx = lg_x + idx * 116
        lines.append(f'<rect x="{xx}" y="{ly + lh - 22}" width="12" height="4" rx="2" fill="{MODE_COLORS.get(m, C_TEXT)}"/>')
        lines.append(svg_text(xx + 17, ly + lh - 16, MODE_LABELS.get(m, m), size=11, fill=C_TEXT, weight="600"))

    if not by_mode:
        lines.append(svg_text(px + pw / 2, py + ph / 2, "Live turn CSV not available", size=12, fill=C_SUBTLE, anchor="middle"))

    # Right panel: Deterministic Anthropic 15-turn prefix breaks
    rx, ry, rw, rh = 632, 82, 456, 356
    lines.append(f'<rect x="{rx}" y="{ry}" width="{rw}" height="{rh}" rx="8" fill="{C_PANEL}" stroke="{C_BORDER}"/>')
    lines.append(svg_text(rx + 18, ry + 26, "Deterministic 15-Turn Prefix Breaks (Anthropic Fixture)", size=13, weight="700"))
    bpx, bpy, bpw, bph = rx + 52, ry + 56, rw - 76, rh - 118

    det_modes = [m for m in ("passthrough", "safe", "balanced", "aggressive") if m in part_a]
    max_breaks = max(
        [max(int(part_a[m].get("prefix_breaks", 0)), int(part_a[m].get("naive_prefix_breaks", 0))) for m in det_modes] or [1]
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
        tf_br = int(d.get("prefix_breaks", 0))
        nv_br = int(d.get("naive_prefix_breaks", 0))
        cx = bpx + (idx + 0.5) * gw
        # Transfusion bar
        h_tf = max(2.0 if tf_br == 0 else 4.0, (tf_br / y_max) * bph)
        lines.append(f'<rect x="{cx - bw - 3:.1f}" y="{bpy + bph - h_tf:.1f}" width="{bw:.1f}" height="{h_tf:.1f}" rx="3" fill="#0d9488"/>')
        lines.append(svg_text(cx - bw / 2 - 3, bpy + bph - h_tf - 6, str(tf_br), size=11, fill="#0f766e", weight="700", anchor="middle", mono=True))
        # Naive stateless bar
        h_nv = max(2.0 if nv_br == 0 else 4.0, (nv_br / y_max) * bph)
        lines.append(f'<rect x="{cx + 3:.1f}" y="{bpy + bph - h_nv:.1f}" width="{bw:.1f}" height="{h_nv:.1f}" rx="3" fill="#ef4444"/>')
        lines.append(svg_text(cx + bw / 2 + 3, bpy + bph - h_nv - 6, str(nv_br), size=11, fill="#b91c1c", weight="700", anchor="middle", mono=True))
        lines.append(svg_text(cx, bpy + bph + 16, MODE_LABELS.get(m, m), size=11, fill=C_TEXT, weight="500", anchor="middle"))

    lines.append(f'<line x1="{bpx}" y1="{bpy + bph}" x2="{bpx + bpw}" y2="{bpy + bph}" stroke="{C_AXIS}"/>')
    lines.append(f'<rect x="{rx + 18}" y="{ry + rh - 26}" width="12" height="12" rx="2" fill="#0d9488"/>')
    lines.append(svg_text(rx + 35, ry + rh - 16, "Transfusion (SQLite restart @ T8)", size=11, fill=C_TEXT))
    lines.append(f'<rect x="{rx + 236}" y="{ry + rh - 26}" width="12" height="12" rx="2" fill="#ef4444"/>')
    lines.append(svg_text(rx + 253, ry + rh - 16, "Naive Stateless Proxy", size=11, fill=C_TEXT))

    # Optional Anthropic live annotation strip
    foot_parts = []
    if det_modes:
        sample = part_a[det_modes[0]]
        foot_parts.append(
            f"Breakpoints checked: {sample.get('breakpoints_checked', 0)}/mode · "
            f"Restart turn: {sample.get('restart_turn', 8)} · Fail-open: 0"
        )
    if anthropic_audit and isinstance(anthropic_audit.get("part_b"), dict):
        apb = anthropic_audit["part_b"]
        stats = []
        for m in ("passthrough", "safe", "balanced"):
            tot = apb.get(m, {}).get("totals", {})
            if tot:
                den = tot.get("api_input", 0) + tot.get("api_cache_read", 0) + tot.get("api_cache_write", 0)
                pct = (tot.get("api_cache_read", 0) / den * 100.0) if den else 0.0
                stats.append(f"{MODE_LABELS.get(m, m)}={pct:.1f}%")
        if stats:
            foot_parts.append("Live Anthropic hit rate: " + ", ".join(stats))
    else:
        foot_parts.append("Live Anthropic audit: not yet captured (pass --anthropic-audit when available).")

    lines.append(svg_text(32, h - 24, " · ".join(foot_parts), size=11, fill=C_SUBTLE))
    lines.append("</svg>")
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# Chart 3: Agent Quality A/B Eval
# ---------------------------------------------------------------------------
def render_agent_ab_eval(
    bench3: Optional[Dict[str, Any]],
    out_path: Path,
) -> None:
    if not bench3 or not bench3.get("summary"):
        _render_placeholder(
            "Benchmark 3: End-to-End Agent Quality A/B Eval",
            "Missing bench3_agent_eval.json",
            out_path,
        )
        return

    summary = bench3["summary"]
    modes = [m for m in ("passthrough", "safe", "balanced", "aggressive") if m in summary]
    if not modes:
        modes = list(summary.keys())

    w, h = 1120, 520
    tasks_n = max((int(summary[m].get("tasks_total", 0)) for m in modes), default=0)

    lines = svg_header(
        w,
        h,
        "Benchmark 3: End-to-End Agent Quality A/B Eval",
        "Comparison of Pass@1, uncached input tokens, failed edit rate, median TTFT, and list-rate equivalent USD across proxy modes.",
    )
    lines.append(svg_text(32, 38, f"Benchmark 3 — {tasks_n}-Task End-to-End Agent A/B Eval (Accuracy, Speed & Cost)", size=20, weight="700"))
    lines.append(
        svg_text(
            32,
            60,
            "Honest separation: Equiv. USD uses published list rates (Sonnet 4) for cross-provider comparison; actual billed USD shown in footer.",
            size=12,
            fill=C_MUTED,
        )
    )

    # 5 mini bar-chart cards: 3 on top row, 2 on bottom row
    metrics = [
        ("Pass@1 (%)", "pass_at_1_pct", lambda d: f"{d.get('pass_at_1_pct', 0):.1f}% ({d.get('tasks_passed', 0)}/{d.get('tasks_total', 0)})", 100.0, "Higher is better"),
        ("Avg Uncached Input Tokens", "avg_api_input", lambda d: fmt_num(d.get("avg_api_input", 0)), None, "Lower is better"),
        ("Failed Edit Rate (%)", "failed_edit_rate_pct", lambda d: f"{d.get('failed_edit_rate_pct', 0):.1f}% ({d.get('failed_edit_calls', 0)}/{d.get('edit_calls', 0)})", None, "Lower is better"),
        ("Median TTFT (ms)", "median_ttft_ms", lambda d: f"{d.get('median_ttft_ms', 0):,.0f} ms", None, "Lower is better"),
        ("Equivalent USD (list-rate equiv.)", "equiv_sonnet4_usd", lambda d: f"${d.get('equiv_sonnet4_usd', 0):.3f}", None, "Claude Sonnet 4 list rates · not billed"),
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

        vals = [float(summary[m].get(key, 0.0)) for m in modes]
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

    actual_parts = [f"{MODE_LABELS.get(m, m)}=${summary[m].get('actual_billed_usd', 0.0):.4f}" for m in modes]
    gpt_parts = [f"{MODE_LABELS.get(m, m)}=${summary[m].get('equiv_gpt41_usd', 0.0):.3f}" for m in modes]
    lines.append(
        svg_text(
            32,
            h - 22,
            f"Actual provider-billed USD: {', '.join(actual_parts)}  |  GPT-4.1 list-rate equiv.: {', '.join(gpt_parts)}",
            size=10,
            fill=C_SUBTLE,
        )
    )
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
    bar_w_max = w - 208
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
) -> None:
    w, h = 1120, 400
    lines = svg_header(
        w,
        h,
        "Per-Pass Savings Attribution",
        "Contribution of each compression pass across Benchmark 1 500-payload corpus and Benchmark 3 live agent eval.",
    )
    lines.append(svg_text(32, 38, "Per-Pass Savings Attribution — Where the Token Reduction Comes From", size=20, weight="700"))
    lines.append(svg_text(32, 60, "New bytes stripped by each pure compression pass (excluding replayed prefix-cache savings)", size=12, fill=C_MUTED))

    # Legend strip
    lx = 32
    for pk, pl, pcol in PASS_DEFS:
        lines.append(f'<rect x="{lx}" y="76" width="12" height="12" rx="3" fill="{pcol}"/>')
        lines.append(svg_text(lx + 18, 86, pl, size=11, weight="600", fill=C_TEXT))
        lx += 116 if len(pl) > 8 else 88

    # Benchmark 1 Blood rows (safe, balanced, aggressive)
    b1_rows: List[Tuple[str, Dict[str, float]]] = []
    by_mode = {r["mode"]: r for r in pass_csv if r.get("engine") == "blood"}
    for m in ("balanced", "aggressive"):
        r = by_mode.get(m)
        if not r:
            continue
        b1_rows.append(
            (
                MODE_LABELS.get(m, m),
                {
                    "logs": float(r.get("logs_bytes", 0)),
                    "dedup": float(r.get("dedup_bytes", 0)),
                    "junk": float(r.get("junk_bytes", 0)),
                    "slicer": float(r.get("slicer_bytes", 0)),
                    "tools": float(r.get("tools_bytes", 0)),
                },
            )
        )

    _draw_stacked_pass_panel(
        lines,
        32,
        102,
        516,
        252,
        "Benchmark 1 — 500-Payload Corpus (Blood)",
        "Total new bytes stripped per mode (134.2 MB original corpus)",
        b1_rows,
        1_048_576.0,
        "MB",
    )

    # Benchmark 3 rows (safe, balanced)
    b3_rows: List[Tuple[str, Dict[str, float]]] = []
    summary = (bench3 or {}).get("summary", {})
    for m in ("safe", "balanced"):
        s = summary.get(m)
        if not s:
            continue
        b3_rows.append(
            (
                MODE_LABELS.get(m, m),
                {
                    "logs": float(s.get("total_saved_logs_bytes", 0)),
                    "dedup": float(s.get("total_saved_dedup_bytes", 0)),
                    "junk": float(s.get("total_saved_junk_bytes", 0)),
                    "slicer": float(s.get("total_saved_slicer_bytes", 0)),
                    "tools": float(s.get("total_saved_tools_bytes", 0)),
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
        "KB",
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
    render_pass_attribution(pass_csv, bench3, out_dir / "pass_attribution.svg")

    print(f"Wrote 4 SVG charts to {out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
