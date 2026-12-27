import json
import re
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

import render_charts as rc

BENCH = Path(__file__).resolve().parent
RESULTS = BENCH / "results"
SKIPPED = {"part_a": {}, "part_b": {"skipped": True, "driver": None}}


def row(driver, mode, turn, read):
    return {"driver": driver, "mode": mode, "turn": turn, "api_input": 0,
            "api_cache_read": read, "api_cache_write": 100 - read}


def live(driver, read):
    return {"part_a": {}, "part_b": {"skipped": False, "driver": driver, "safe": {
        "turns": [row(driver, "safe", t, read) for t in (1, 2)]}}}


class ChartTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name)

    def cache(self, *args):
        rc.render_cache_integrity(*args, self.out / "c.svg")
        return (self.out / "c.svg").read_text()

    def passes(self, summary):
        rc.render_pass_attribution([], {"summary": summary}, self.out / "p.svg")
        return (self.out / "p.svg").read_text()

    def test_offline_main_audit_uses_live_anthropic_turns(self):
        svg = self.cache(SKIPPED, [], live("claude", 98))
        self.assertIn("Hit Rate % (claude)", svg)
        self.assertEqual(svg.count("<polyline"), 1)
        self.assertNotIn("None", svg)
        self.assertNotIn("skipped", svg)

    def test_live_main_audit_is_preferred(self):
        turns = [row("opencode-nvidia", "safe", t, 50) for t in (1, 2)]
        svg = self.cache(live("opencode-nvidia", 50), turns, live("claude", 98))
        self.assertIn("Hit Rate % (opencode-nvidia)", svg)
        self.assertNotIn("(claude)", svg)

    def test_restricted_tools_run_is_labelled_invalid(self):
        note = "Restricted tools, uncontrolled warmth: not for cost or savings"
        self.assertIn(note, self.cache(SKIPPED, [], live("claude", 98)))
        normal = live("claude", 98)
        normal["part_b"]["setup"] = {"tool_loading": "default"}
        self.assertNotIn(note, self.cache(SKIPPED, [], normal))
        turns = [row("claude", "safe", t, 98) for t in (1, 2)]
        self.assertNotIn(note, self.cache(normal, turns, live("claude", 98)))
        self.assertIn(note, self.cache(live("claude", 98), turns, None))
        turns = [row("opencode-nvidia", "safe", t, 50) for t in (1, 2)]
        self.assertNotIn(note, self.cache(live("opencode-nvidia", 50), turns, live("claude", 98)))

    def test_no_live_run_says_so(self):
        for anthropic in (None, SKIPPED):
            svg = self.cache(SKIPPED, [], anthropic)
            self.assertIn("Live audit was skipped", svg)
            self.assertIn("(no live run)", svg)
            self.assertNotIn("(None)", svg)

    def test_benchmark_3_includes_aggressive(self):
        svg = self.passes({
            "passthrough": {"total_saved_logs_bytes": 0},
            "safe": {"total_saved_logs_bytes": 1024},
            "balanced": {"total_saved_slicer_bytes": 2048},
            "aggressive": {"total_saved_tools_bytes": 4096}})
        self.assertIn(">4.0 KiB<", svg)
        self.assertIn("Aggressive split: Tool Minifier 100.0%", svg)

    def test_benchmark_3_omits_modes_without_data(self):
        svg = self.passes({"safe": {"total_saved_logs_bytes": 1024}})
        self.assertNotIn(">Aggressive<", svg)

    def test_committed_charts_match_the_artifacts(self):
        rc.main(["--results-dir", str(RESULTS), "--out-dir", str(self.out)])
        names = sorted(p.name for p in self.out.glob("*.svg"))
        self.assertEqual(len(names), 4)
        for name in names:
            svg = (self.out / name).read_text()
            self.assertEqual(svg, (BENCH / "charts" / name).read_text(), name)
            self.assertNotIn("(None)", svg)

    def test_plotted_hit_rates_come_from_the_audit(self):
        rc.main(["--results-dir", str(RESULTS), "--out-dir", str(self.out)])
        root = ET.parse(self.out / "cache_integrity.svg").getroot()
        lines = root.findall("{http://www.w3.org/2000/svg}polyline")
        audit = json.loads((RESULTS / "bench2_cache_audit_anthropic.json").read_text())
        modes = ("passthrough", "safe", "balanced", "aggressive")
        self.assertEqual([p.get("stroke") for p in lines], [rc.MODE_COLORS[m] for m in modes])
        # Plot area: 0% at y=388, 100% at y=134.
        for line, mode in zip(lines, modes):
            ys = [float(y) for y in re.findall(r",([\d.]+)", line.get("points"))]
            turns = audit["part_b"][mode]["turns"]
            self.assertEqual(len(ys), len(turns))
            for y, t in zip(ys, turns):
                total = t["api_input"] + t["api_cache_read"] + t["api_cache_write"]
                self.assertAlmostEqual((388 - y) / 254, t["api_cache_read"] / total, delta=0.001)


if __name__ == "__main__":
    unittest.main()
