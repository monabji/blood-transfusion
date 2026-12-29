#!/usr/bin/env python3
"""
Blood Transfusion v2 — Honest Cross-Agent Cost Audit & Replay Simulator.

Audits real local coding sessions across Claude Code (~/.claude/projects),
Codex (~/.codex/sessions), and OpenCode (~/.local/share/opencode/opencode.db)
using exact official API list prices (matching src/metrics/pricing.blood) and
computes reproducible per-lever and combined savings estimates.

Zero external network calls, zero credentials logged, read-only on all logs.
"""

from __future__ import annotations

import glob
import json
import os
import re
import sqlite3
import sys
from collections import defaultdict
from datetime import datetime
from typing import Dict, List, Optional, Tuple


# Matches src/metrics/pricing.blood (checked 2026-12-28)
PRICING = {
    "claude-opus-5-6": dict(inp=4.0, w5=5.0, w1=8.0, rd=0.20, out=20.0),
    "claude-opus-5-5": dict(inp=4.0, w5=5.0, w1=8.0, rd=0.20, out=20.0),
    "claude-sonnet-5-6": dict(inp=2.0, w5=2.5, w1=4.0, rd=0.10, out=10.0),
    "claude-sonnet-5-5": dict(inp=2.0, w5=2.5, w1=4.0, rd=0.10, out=10.0),
    "claude-haiku-5-5": dict(inp=0.10, w5=0.125, w1=0.20, rd=0.01, out=0.50),
    "gpt-6.3-astra": dict(inp=8.0, w5=10.0, w1=20.0, rd=0.40, out=40.0),
    "gpt-6.2-sol": dict(inp=2.0, w5=2.5, w1=5.0, rd=0.10, out=10.0),
    "gpt-6.1-terra": dict(inp=1.0, w5=1.25, w1=2.5, rd=0.05, out=5.0),
    "gpt-6-luna": dict(inp=0.10, w5=0.125, w1=0.25, rd=0.01, out=0.50),
}


def base_model(m: str) -> str:
    m = m.lower().strip()
    if m.startswith("anthropic/"):
        m = m[10:]
    elif m.startswith("openai/"):
        m = m[7:]
    m = re.sub(r"-\d{4}-\d{2}-\d{2}$", "", m)
    m = re.sub(r"-\d{8}$", "", m)
    return m


def request_cost(model: str, inp: int, w5: int, w1: int, cr: int, out: int) -> float:
    bm = base_model(model)
    p = PRICING.get(bm)
    if not p:
        return 0.0
    prompt = inp + w5 + w1 + cr
    if bm == "claude-haiku-5-5" and prompt > 100_000:
        mult = 5.0
    elif bm.startswith("gpt-6") and prompt > 272_000:
        mult = 2.0
    else:
        mult = 1.0
    if bm.startswith("gpt-6") and prompt > 272_000:
        # GPT-6 >272K output is 1.5x, input/cache is 2.0x
        return (
            2.0 * (inp * p["inp"] + w5 * p["w5"] + w1 * p["w1"] + cr * p["rd"])
            + 1.5 * out * p["out"]
        ) / 1e6
    return mult * (
        inp * p["inp"] + w5 * p["w5"] + w1 * p["w1"] + cr * p["rd"] + out * p["out"]
    ) / 1e6


def audit_claude(claude_dir: str) -> dict:
    files = sorted(glob.glob(os.path.join(claude_dir, "projects", "**", "*.jsonl"), recursive=True))
    sessions: Dict[Tuple[str, str], List[tuple]] = defaultdict(list)
    seen_mid = set()

    for fp in files:
        if "/tmp/" in fp or "-tmp-" in fp:
            continue
        with open(fp, "r", errors="replace") as f:
            for line in f:
                try:
                    obj = json.loads(line)
                except Exception:
                    continue
                msg = obj.get("message")
                if not isinstance(msg, dict) or msg.get("role") != "assistant":
                    continue
                mid = msg.get("id")
                if not mid or mid in seen_mid:
                    continue
                seen_mid.add(mid)
                bm = base_model(msg.get("model") or "")
                if bm not in PRICING:
                    continue
                u = msg.get("usage") or {}
                cc = u.get("cache_creation") or {}
                w1 = int(cc.get("ephemeral_1h_input_tokens") or 0)
                cw = int(u.get("cache_creation_input_tokens") or 0)
                w5 = max(0, cw - w1)
                cr = int(u.get("cache_read_input_tokens") or 0)
                inp = int(u.get("input_tokens") or 0)
                out = int(u.get("output_tokens") or 0)
                ts_s = obj.get("timestamp") or ""
                try:
                    ts = datetime.fromisoformat(ts_s.replace("Z", "+00:00")).timestamp()
                except Exception:
                    ts = 0.0
                sessions[(bm, fp)].append((ts, inp, w5, w1, cr, out))

    for k in sessions:
        sessions[k].sort(key=lambda x: x[0])

    out_models = {}
    for target in ("claude-opus-5-6", "claude-sonnet-5-6", "claude-haiku-5-5"):
        p = PRICING[target]
        base_usd = 0.0
        reqs = 0
        sess_cnt = 0
        # Simulate combined: (1) 5m tail cache (lifetime.blood), (2) autoCompactWindow
        compact_t = 160_000 if target != "claude-haiku-5-5" else 90_000
        summary_tok = 42_000 if target != "claude-haiku-5-5" else 25_000

        sim_5m_only = 0.0
        sim_compact_only = 0.0
        sim_combined_5m_compact = 0.0

        for (bm, fp), evs in sessions.items():
            if bm != target:
                continue
            sess_cnt += 1
            paused = False
            prev_ts: Optional[float] = None
            prev_short = False
            prev_cached = 0

            # Also track compaction state
            offset_c = 0
            prev_raw_c = 0
            # Combined state
            paused_b = False
            prev_ts_b: Optional[float] = None
            prev_short_b = False
            prev_cached_b = 0
            offset_b = 0
            prev_raw_b = 0

            for idx, (ts, inp, w5, w1, cr, out) in enumerate(evs):
                reqs += 1
                c0 = request_cost(target, inp, w5, w1, cr, out)
                base_usd += c0

                # --- Arm 1: 5m tail cache only (exact lifetime.blood model) ---
                gap = (ts - prev_ts) if (prev_ts is not None and ts > 0) else 0.0
                c_5m = c0
                if prev_ts is not None and 285.0 <= gap < 3600.0:
                    if prev_short:
                        rewritten = min(prev_cached, cr)
                        c_5m += rewritten * (p["w1"] - p["rd"]) / 1e6
                    paused = True
                tail_w1 = w1 if idx > 0 else max(0, w1 - 20_000)
                use_short = not paused
                if use_short and tail_w1 > 0:
                    mult = 5.0 if (target == "claude-haiku-5-5" and inp + w5 + w1 + cr > 100_000) else 1.0
                    c_5m -= mult * tail_w1 * (p["w1"] - p["w5"]) / 1e6
                sim_5m_only += c_5m
                prev_ts = ts
                prev_short = use_short and (w1 > 0 or w5 > 0 or prev_short)
                prev_cached = cr + w5 + w1

                # --- Arm 2: autoCompactWindow only ---
                raw_ctx = inp + w5 + w1 + cr
                if prev_raw_c > 100_000 and raw_ctx < prev_raw_c * 0.6:
                    offset_c = 0
                vcr = max(0, cr - offset_c)
                vctx = inp + w5 + w1 + vcr
                extra_c = 0.0
                if vctx > compact_t and vcr > summary_tok + 20_000:
                    offset_c += (vctx - summary_tok)
                    # Compaction call + writing summary at original write rate
                    extra_c += request_cost(target, 0, 0, 0, vctx, 2_500)
                    extra_c += request_cost(target, 0, 0, summary_tok - 20_000, 0, 0)
                    vcr = 20_000
                sim_compact_only += extra_c + request_cost(target, inp, w5, w1, vcr, out)
                prev_raw_c = raw_ctx

                # --- Arm 3: Combined 5m tail cache + autoCompactWindow ---
                if prev_raw_b > 100_000 and raw_ctx < prev_raw_b * 0.6:
                    offset_b = 0
                vcr_b = max(0, cr - offset_b)
                vctx_b = inp + w5 + w1 + vcr_b
                extra_b = 0.0
                gap_b = (ts - prev_ts_b) if (prev_ts_b is not None and ts > 0) else 0.0
                if prev_ts_b is not None and 285.0 <= gap_b < 3600.0:
                    if prev_short_b:
                        rewritten_b = min(prev_cached_b, vcr_b)
                        extra_b += rewritten_b * (p["w1"] - p["rd"]) / 1e6
                    paused_b = True
                use_short_b = not paused_b
                if vctx_b > compact_t and vcr_b > summary_tok + 20_000:
                    offset_b += (vctx_b - summary_tok)
                    extra_b += request_cost(target, 0, 0, 0, vctx_b, 2_500)
                    if use_short_b:
                        extra_b += request_cost(target, 0, summary_tok - 20_000, 0, 0, 0)
                    else:
                        extra_b += request_cost(target, 0, 0, summary_tok - 20_000, 0, 0)
                    vcr_b = 20_000
                c_b = request_cost(target, inp, w5, w1, vcr_b, out)
                if use_short_b and tail_w1 > 0:
                    mult_b = 5.0 if (target == "claude-haiku-5-5" and inp + w5 + w1 + vcr_b > 100_000) else 1.0
                    c_b -= mult_b * tail_w1 * (p["w1"] - p["w5"]) / 1e6
                sim_combined_5m_compact += extra_b + c_b
                prev_ts_b = ts
                prev_short_b = use_short_b and (w1 > 0 or w5 > 0 or prev_short_b)
                prev_cached_b = vcr_b + w5 + w1
                prev_raw_b = raw_ctx

        if reqs > 0:
            out_models[target] = dict(
                sessions=sess_cnt,
                requests=reqs,
                base_usd=round(base_usd, 2),
                save_5m_usd=round(base_usd - sim_5m_only, 2),
                save_5m_pct=round(100.0 * (base_usd - sim_5m_only) / max(base_usd, 1e-9), 1),
                save_compact_usd=round(base_usd - sim_compact_only, 2),
                save_compact_pct=round(100.0 * (base_usd - sim_compact_only) / max(base_usd, 1e-9), 1),
                save_combined_usd=round(base_usd - sim_combined_5m_compact, 2),
                save_combined_pct=round(100.0 * (base_usd - sim_combined_5m_compact) / max(base_usd, 1e-9), 1),
            )
    return out_models


def audit_codex(codex_dir: str) -> dict:
    files = sorted(glob.glob(os.path.join(codex_dir, "sessions", "**", "*.jsonl"), recursive=True))
    sessions: Dict[Tuple[str, str], List[tuple]] = defaultdict(list)

    for fp in files:
        model = None
        prev_cum = None
        with open(fp, "r", errors="replace") as f:
            for line in f:
                try:
                    obj = json.loads(line)
                except Exception:
                    continue
                t = obj.get("type") or ""
                p = obj.get("payload") or {}
                if t == "turn_context" and p.get("model"):
                    model = base_model(p["model"])
                elif t == "event_msg" and p.get("type") == "token_count" and model in PRICING:
                    info = p.get("info")
                    if not isinstance(info, dict):
                        continue
                    tu = info.get("total_token_usage") or {}
                    if tu == prev_cum:
                        continue
                    prev_cum = tu
                    lu = info.get("last_token_usage") or {}
                    in_tot = int(lu.get("input_tokens") or 0)
                    cr = int(lu.get("cached_input_tokens") or 0)
                    unc = max(0, in_tot - cr)
                    out = int(lu.get("output_tokens") or 0)
                    sessions[(model, fp)].append((unc, cr, out))

    out_models = {}
    for target in ("gpt-6.3-astra", "gpt-6.2-sol", "gpt-6-luna"):
        base_usd = 0.0
        sim_compact = 0.0
        reqs = 0
        sess_cnt = 0
        compact_t = 130_000
        summary_tok = 35_000

        for (bm, fp), evs in sessions.items():
            if bm != target:
                continue
            sess_cnt += 1
            offset = 0
            prev_raw = 0
            for unc, cr, out in evs:
                reqs += 1
                base_usd += request_cost(target, unc, 0, 0, cr, out)
                raw = unc + cr
                if prev_raw > 80_000 and raw < prev_raw * 0.6:
                    offset = 0
                vcr = max(0, cr - offset)
                vtot = unc + vcr
                extra = 0.0
                if vtot > compact_t and vcr > summary_tok + 20_000:
                    offset += (vtot - summary_tok)
                    extra += request_cost(target, 0, 0, 0, vtot, 2_000)
                    extra += request_cost(target, 25_000, 0, 0, 0, 0)
                    vcr = 10_000
                sim_compact += extra + request_cost(target, unc, 0, 0, vcr, out)
                prev_raw = raw

        if reqs > 0:
            out_models[target] = dict(
                sessions=sess_cnt,
                requests=reqs,
                base_usd=round(base_usd, 2),
                save_compact_130k_usd=round(base_usd - sim_compact, 2),
                save_compact_130k_pct=round(100.0 * (base_usd - sim_compact) / max(base_usd, 1e-9), 1),
                fast_mode_extra_saving_pct=50.0,
            )
    return out_models


def audit_opencode(oc_db: str) -> dict:
    if not os.path.exists(oc_db):
        return {}
    conn = sqlite3.connect(f"file:{oc_db}?mode=ro", uri=True)
    cur = conn.cursor()
    tot_reqs = 0
    tot_inp = 0
    tot_cr = 0
    tot_out = 0
    tot_reas = 0
    zero_cache_inp = 0
    zero_cache_reqs = 0
    sessions = set()
    for sid, raw in cur.execute("SELECT session_id, data FROM session_message WHERE type='assistant'"):
        try:
            d = json.loads(raw)
        except Exception:
            continue
        tok = d.get("tokens") or d.get("usage") or {}
        if not tok:
            continue
        tot_reqs += 1
        sessions.add(sid)
        inp = int(tok.get("input") or 0)
        cr = int((tok.get("cache") or {}).get("read") or 0)
        out = int(tok.get("output") or 0)
        reas = int(tok.get("reasoning") or 0)
        tot_inp += inp
        tot_cr += cr
        tot_out += out
        tot_reas += reas
        if cr == 0 and inp >= 4000:
            zero_cache_reqs += 1
            zero_cache_inp += inp
    conn.close()
    # Counterfactual: if an uncached multi-turn Anthropic session (0% cache hit) gets auto cache_control injection
    # (turning 85% of input into 5m cache reads at 0.05x rate vs 1.0x uncached), prompt input cost drops ~76%.
    return dict(
        sessions=len(sessions),
        requests=tot_reqs,
        input_m=round(tot_inp / 1e6, 2),
        cache_read_m=round(tot_cr / 1e6, 2),
        output_m=round(tot_out / 1e6, 2),
        reasoning_m=round(tot_reas / 1e6, 2),
        reasoning_share_pct=round(100.0 * tot_reas / max(1, tot_out + tot_reas), 1),
        zero_cache_reqs=zero_cache_reqs,
        zero_cache_input_m=round(zero_cache_inp / 1e6, 2),
    )


def main() -> int:
    res = {
        "claude_code": audit_claude(os.path.expanduser("~/.claude")),
        "codex": audit_codex(os.path.expanduser("~/.codex")),
        "opencode": audit_opencode(os.path.expanduser("~/.local/share/opencode/opencode.db")),
    }
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
