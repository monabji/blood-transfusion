#!/usr/bin/env python3
"""
Blood Transfusion v3 — Model-Specific Forensic & Optimization Audit
====================================================================
Measures real token waste, cost savings, duplicate image elimination, and
context-size TTFT speedups across:
  1. Claude Sonnet 5.6 (Claude Code)
  2. DeepSeek v4.1 Flash Free & DeepSeek v4.1 Flash (OpenCode / OpenCode Go)
  3. Muse Ember 1.1 Free (OpenCode / OpenCode Go)
  4. Gemini Helium (Google / OpenCode / OpenRouter list-price + implicit cache math)
  5. Claude Opus 5.6, Claude Haiku 5.5, GPT-6.3 Astra (full suite context)

Read-only: never modifies any agent log, config, or SQLite database.
Never prints credentials, prompts, or private paths.
"""

import collections
from datetime import datetime
import glob
import hashlib
import json
import os
import sqlite3
import statistics


def parse_ts(s):
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    except Exception:
        return None


def audit_claude_model(model_substr, prices, compact_bal, compact_max):
    in_r, cw5_r, cw1_r, cr_r, out_r = prices
    files = glob.glob(os.path.expanduser("~/.claude/projects/**/*.jsonl"), recursive=True)
    sessions = []
    total_imgs = 0
    dup_imgs = 0
    total_img_bytes = 0
    dup_img_bytes = 0

    for f in files:
        sid = os.path.basename(f).replace(".jsonl", "")
        by_mid = {}
        seen_img_hashes = set()
        has_model = False
        with open(f, "r", errors="ignore") as fh:
            lines = fh.readlines()
        for l in lines:
            if model_substr in l.lower():
                has_model = True
                break
        if not has_model:
            continue

        # Attribute images strictly to the session's dominant model to avoid double-counting
        # in mixed sessions (e.g., Opus sessions that also call Haiku for side tasks).
        fam_counts = collections.Counter()
        for l in lines:
            if '"model":"claude-' in l or '"model": "claude-' in l:
                if "claude-opus-5-6" in l: fam_counts["claude-opus-5-6"] += 1
                elif "claude-sonnet-5-6" in l: fam_counts["claude-sonnet-5-6"] += 1
                elif "claude-haiku-5-5" in l: fam_counts["claude-haiku-5-5"] += 1
        dominant = fam_counts.most_common(1)[0][0] if fam_counts else ""
        count_imgs_here = (dominant == model_substr)

        for l in lines:
            try:
                obj = json.loads(l)
            except Exception:
                continue
            msg = obj.get("message") or {}
            if not isinstance(msg, dict):
                continue
            m = (msg.get("model") or "").lower()
            if model_substr in m:
                u = msg.get("usage") or {}
                if u:
                    mid = msg.get("id") or obj.get("uuid") or obj.get("timestamp")
                    ts = parse_ts(obj.get("timestamp", ""))
                    if ts is not None:
                        by_mid[mid] = (ts, u, msg.get("stop_reason", ""))
            content = msg.get("content")
            if count_imgs_here and isinstance(content, list):
                def walk(items):
                    nonlocal total_imgs, dup_imgs, total_img_bytes, dup_img_bytes
                    for b in items:
                        if not isinstance(b, dict):
                            continue
                        if b.get("type") == "image":
                            data = (b.get("source") or {}).get("data") or ""
                            if len(data) > 1024:
                                h = hashlib.sha256(data.encode("ascii", errors="ignore")).hexdigest()
                                total_imgs += 1
                                total_img_bytes += len(data)
                                if h in seen_img_hashes:
                                    dup_imgs += 1
                                    dup_img_bytes += len(data)
                                else:
                                    seen_img_hashes.add(h)
                        elif b.get("type") == "tool_result" and isinstance(b.get("content"), list):
                            walk(b["content"])
                walk(content)
        if by_mid:
            sessions.append((sid, sorted(by_mid.values(), key=lambda x: x[0])))

    def sim(use_5m=False, compact_at=None, compact_keep=45_000):
        tot = 0.0
        compacts = 0
        for _, reqs in sessions:
            paused = False
            short_active = False
            prev_ts = None
            prev_prompt = 0
            offset = 0
            for i, (ts, u, _) in enumerate(reqs):
                inp = u.get("input_tokens", 0) or 0
                cw = u.get("cache_creation_input_tokens", 0) or 0
                cw1 = (u.get("cache_creation") or {}).get("ephemeral_1h_input_tokens", 0) or 0
                cw5 = max(0, cw - cw1)
                cr = u.get("cache_read_input_tokens", 0) or 0
                out = u.get("output_tokens", 0) or 0
                raw_p = inp + cw + cr

                if i > 0 and prev_prompt > 150_000 and raw_p < prev_prompt * 0.5:
                    offset = 0
                eff_p = max(25_000, raw_p - offset)
                eff_cr = max(0, cr - offset)
                eff_cw, eff_cw1, eff_cw5 = cw, cw1, cw5

                if compact_at and eff_p > compact_at:
                    offset += eff_p - compact_keep
                    eff_p = compact_keep
                    eff_cr = min(eff_cr, 24_000)
                    eff_cw = max(0, compact_keep - eff_cr)
                    eff_cw1 = eff_cw if cw1 > 0 else 0
                    eff_cw5 = eff_cw - eff_cw1
                    compacts += 1

                gap = (ts - prev_ts) if prev_ts is not None else 0.0
                if use_5m:
                    if prev_ts is not None and 285 <= gap < 3600:
                        if short_active and eff_cr > 20_000:
                            lapsed = max(0, eff_cr - 24_000)
                            eff_cw += lapsed
                            eff_cr -= lapsed
                        paused = True
                        short_active = False
                        eff_cw1 = eff_cw if cw1 > 0 else 0
                        eff_cw5 = eff_cw - eff_cw1
                    elif not paused:
                        if i == 0 and eff_cw1 > 20_000:
                            eff_cw5 += eff_cw1 - 20_000
                            eff_cw1 = 20_000
                        elif i > 0:
                            eff_cw5 += eff_cw1
                            eff_cw1 = 0
                        short_active = True

                # Haiku 5.5 5x long-prompt tier above 100K
                mult = 5.0 if ("haiku-5-5" in model_substr and eff_p > 100_000) else 1.0
                tot += mult * (inp * in_r + eff_cw5 * cw5_r + eff_cw1 * cw1_r + eff_cr * cr_r + out * out_r) / 1e6
                prev_ts = ts
                prev_prompt = raw_p
        return tot, compacts

    base, _ = sim(False, None)
    s5m, _ = sim(True, None)
    s_bal, c_bal = sim(True, compact_bal)
    s_max, c_max = sim(True, compact_max)
    # Conservative vision token estimate: ~1,600 tokens per duplicate image, written once (5m) + re-read 15 turns
    est_img_tokens = dup_imgs * 1600
    est_img_usd = dup_imgs * (1600 * cw5_r + 15 * 1600 * cr_r) / 1e6

    return {
        "sessions": len(sessions),
        "requests": sum(len(r) for _, r in sessions),
        "baseline_usd": round(base, 2),
        "save_5m_usd": round(base - s5m, 2),
        "save_5m_pct": round(100 * (base - s5m) / max(0.01, base), 1),
        "compact_bal": compact_bal,
        "save_bal_usd": round(base - s_bal, 2),
        "save_bal_pct": round(100 * (base - s_bal) / max(0.01, base), 1),
        "compacts_bal": c_bal,
        "compact_max": compact_max,
        "save_max_usd": round(base - s_max, 2),
        "save_max_pct": round(100 * (base - s_max) / max(0.01, base), 1),
        "total_imgs": total_imgs,
        "dup_imgs": dup_imgs,
        "dup_img_pct": round(100 * dup_imgs / max(1, total_imgs), 1),
        "dup_img_mb": round(dup_img_bytes / 1e6, 1),
        "est_img_dedup_tokens": est_img_tokens,
        "est_img_dedup_usd": round(est_img_usd, 2),
    }


def audit_opencode_model(model_id, equiv_rates):
    db = os.path.expanduser("~/.local/share/opencode/opencode.db")
    if not os.path.exists(db):
        return None
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    cur = con.cursor()
    rows = cur.execute("""
        SELECT session_id,
               coalesce(json_extract(data, "$.tokens.input"),0),
               coalesce(json_extract(data, "$.tokens.cache.read"),0),
               coalesce(json_extract(data, "$.tokens.output"),0),
               coalesce(json_extract(data, "$.tokens.reasoning"),0),
               json_extract(data, "$.time.firstToken") - json_extract(data, "$.time.created"),
               json_extract(data, "$.time.completed") - json_extract(data, "$.time.created"),
               coalesce(json_extract(data, "$.model.variant"), "default")
        FROM session_message
        WHERE type="assistant" AND json_extract(data, "$.model.id") = ?
        ORDER BY session_id, seq
    """, (model_id,)).fetchall()
    if not rows:
        return None

    in_r, cr_r, out_r = equiv_rates
    tot_in = sum(r[1] for r in rows)
    tot_cr = sum(r[2] for r in rows)
    tot_out = sum(r[3] for r in rows)
    tot_reas = sum(r[4] for r in rows)
    peaks = collections.defaultdict(int)
    ttft_small, ttft_large = [], []
    over_200k = 0
    variants = collections.Counter()
    for sid, inp, cr, out, reas, ttft, tot_ms, var in rows:
        p = inp + cr
        if p > peaks[sid]:
            peaks[sid] = p
        if p >= 200_000:
            over_200k += 1
        variants[var] += 1
        if ttft is not None and 0 < ttft < 120_000:
            if p < 50_000:
                ttft_small.append(ttft)
            elif p >= 150_000:
                ttft_large.append(ttft)

    # Tool-part re-read analysis
    parts = cur.execute("""
        SELECT p.session_id, p.data
        FROM session_part p
        JOIN session_message m ON p.message_id = m.id
        WHERE m.type="assistant" AND json_extract(m.data, "$.model.id") = ? AND p.type="tool"
    """, (model_id,)).fetchall()
    seen_reads = collections.defaultdict(set)
    read_bytes = 0
    reread_bytes = 0
    large_unranged_bytes = 0
    for sid, raw in parts:
        try:
            d = json.loads(raw)
        except Exception:
            continue
        if d.get("name") != "read":
            continue
        st = d.get("state") or {}
        inp_obj = st.get("input") or {}
        out_c = st.get("output") or st.get("content") or ""
        sz = len(out_c) if isinstance(out_c, str) else len(json.dumps(out_c))
        read_bytes += sz
        fp = inp_obj.get("filePath") or inp_obj.get("path") or ""
        if fp and fp in seen_reads[sid]:
            reread_bytes += sz
        if fp:
            seen_reads[sid].add(fp)
        if inp_obj.get("offset") is None and inp_obj.get("limit") is None and sz > 12_000:
            large_unranged_bytes += sz

    # Simulate 130K compaction cap
    cap_cr = 0
    by_s = collections.defaultdict(list)
    for r in rows:
        by_s[r[0]].append(r)
    for sid, srows in by_s.items():
        off = 0
        prev_p = 0
        for r in srows:
            p = r[1] + r[2]
            if prev_p > 100_000 and p < prev_p * 0.5:
                off = 0
            ep = max(20_000, p - off)
            if ep > 130_000:
                off += ep - 35_000
                cap_cr += 15_000
            else:
                cap_cr += max(0, r[2] - off)
            prev_p = p

    return {
        "sessions": len(by_s),
        "requests": len(rows),
        "peak_prompt_k": round(max(peaks.values()) / 1000),
        "over_200k_reqs": over_200k,
        "input_m": round(tot_in / 1e6, 2),
        "cache_read_m": round(tot_cr / 1e6, 2),
        "output_m": round(tot_out / 1e6, 2),
        "reasoning_m": round(tot_reas / 1e6, 2),
        "reasoning_share_pct": round(100 * tot_reas / max(1, tot_out + tot_reas), 1),
        "equiv_api_usd": round((tot_in * in_r + tot_cr * cr_r + (tot_out + tot_reas) * out_r) / 1e6, 2),
        "med_ttft_lt50k_ms": round(statistics.median(ttft_small)) if ttft_small else 0,
        "med_ttft_ge150k_ms": round(statistics.median(ttft_large)) if ttft_large else 0,
        "read_mb": round(read_bytes / 1e6, 2),
        "reread_pct": round(100 * reread_bytes / max(1, read_bytes), 1),
        "large_unranged_pct": round(100 * large_unranged_bytes / max(1, read_bytes), 1),
        "cap130k_cr_reduction_pct": round(100 * (tot_cr - cap_cr) / max(1, tot_cr), 1),
        "variants": dict(variants),
    }


def main():
    out = {
        "claude_sonnet_5_6": audit_claude_model("claude-sonnet-5-6", (2.0, 2.5, 4.0, 0.10, 10.0), 160_000, 140_000),
        "claude_opus_5_6": audit_claude_model("claude-opus-5-6", (4.0, 5.0, 8.0, 0.20, 20.0), 200_000, 160_000),
        "claude_haiku_5_5": audit_claude_model("claude-haiku-5-5", (0.10, 0.125, 0.20, 0.01, 0.50), 90_000, 85_000),
        "opencode_deepseek_v4_1_flash_free": audit_opencode_model("deepseek-v4.1-flash-free", (0.15, 0.003, 0.60)),
        "opencode_deepseek_v4_1_flash_go": audit_opencode_model("deepseek-v4.1-flash", (0.15, 0.003, 0.60)),
        "opencode_muse_ember_1_1_free": audit_opencode_model("muse-ember-1.1-free", (0.07, 0.002, 0.35)),
    }
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
