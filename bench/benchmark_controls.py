"""Shared controls for live benchmarks. Requested TTL does not prove cache warmth."""


def add_cache_ttl(parser):
    parser.add_argument("--cache-ttl", choices=("default", "5m", "1h"), default="default",
                        help="Request the same cache lifetime in every arm, including baseline. "
                             "Default preserves existing client and mode settings.")


def claude_env(env, ttl):
    if ttl != "default":
        env["CLAUDE_CODE_PROMPT_CACHE_TTL"] = ttl
        env["CLAUDE_CODE_SUBAGENT_PROMPT_CACHE_TTL"] = ttl
    return env


def cache_label(row):
    return row.get("cache_ttl", "5m" if row["mode"].removesuffix("-low").endswith("-5m")
                   else "default")


def per_solved(solved, cost, seconds):
    return dict(usd_per_solved_task=round(cost / solved, 8) if solved and cost is not None else None,
                wall_s_per_solved_task=round(seconds / solved, 3) if solved and seconds is not None else None)


def priced(row):
    return (row.get("attempt_usage_complete", row.get("attempts", 1) == 1)
            and row.get("cost_provenance") == "proxy_priced"
            and row.get("turns", 0) > 0 and row.get("tap_ok_count") == row["turns"]
            and row.get("total_attempt_actual_billed_usd", 0) > 0)
