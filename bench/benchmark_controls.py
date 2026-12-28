"""Shared controls for live benchmarks. Requested TTL does not prove cache warmth."""

from typing import Any, Dict, Optional

ATTEMPT_USAGE_RULE = "all_inference_requests_priced_v1"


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


def attempt_cost(row: Dict[str, Any]) -> Optional[float]:
    """Return a total only when the corrected rule verified every attempt."""
    if (row.get("attempt_usage_rule") != ATTEMPT_USAGE_RULE
            or row.get("attempt_usage_complete") is not True
            or row.get("cost_provenance") != "proxy_priced"):
        return None
    cost = row.get("total_attempt_actual_billed_usd")
    return cost if type(cost) in (int, float) and 0 < cost < float("inf") else None


def priced(row):
    return (attempt_cost(row) is not None
            and row.get("turns", 0) > 0 and row.get("tap_ok_count") == row["turns"])
