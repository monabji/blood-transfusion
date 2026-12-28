"""Render a GitHub-safe chart from paired usage records. No external assets."""
from pathlib import Path
from statistics import mean

from compare_sessions import compare, load, prompt

ROOT = Path(__file__).parent
DATA = ROOT / "results/long-edits"


def chart():
    svg = ['''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1000 488" role="img" aria-labelledby="title desc">
<title id="title">The cost of reading and revisiting code</title>
<desc id="desc">Mean peak prompt tokens per turn. The two models reviewed different sets of Python modules. The final four turns revisit earlier files.</desc>
<rect width="1000" height="488" rx="18" fill="#10151d"/>
<g font-family="system-ui,sans-serif" fill="#f1f5f9">
<text x="38" y="46" font-size="25" font-weight="700">How much context does a review carry?</text>
<text x="38" y="76" fill="#bbc6d6" font-size="16">Mean peak prompt per turn  /  10 module reads, then 4 revisits</text>
<path d="M649 42h32" stroke="#aab8d0" stroke-width="4"/><text x="692" y="47" font-size="15">Passthrough</text>
<path d="M825 42h32" stroke="#42e1c0" stroke-width="4"/><text x="867" y="47" font-size="15">Balanced</text>''']
    for i, (file, label, ceiling) in enumerate([("haiku.json", "Haiku 5.5", 300000), ("luna.jsonl", "GPT-6 Luna", 100000)]):
        rows = load(DATA / file)
        summary = compare(rows)["balanced"]
        assert not summary["unpaired"] and all(len(row["turns"]) == 14 for row in rows)
        x = 38 + i * 485
        left = x + 54
        saving = -summary["changes"]["cost"]["change"]
        svg.append(f'''<text x="{x}" y="127" font-weight="650" font-size="21">{label}</text>
<text x="{x+435}" y="127" fill="#42e1c0" font-size="18" text-anchor="end">{saving:.1%} lower cost</text>
<rect x="{left+9.5*29}" y="157" width="108" height="214" fill="#222e40"/>''')
        for step in range(4):
            y = 371 - step * 70
            tick = round(ceiling / 3000 * step)
            svg.append(f'<path d="M{left} {y}h383" stroke="#364357"/><text x="{left-10}" y="{y+5}" fill="#bbc6d6" font-size="14" text-anchor="end">{tick}k</text>')
        for arm, color in [("passthrough", "#aab8d0"), ("balanced", "#42e1c0")]:
            peaks = [mean(max(map(prompt, r["turns"][t]["requests"])) for r in rows if r["arm"] == arm) for t in range(14)]
            points = [(left+29*t, 371-210*peak/ceiling) for t, peak in enumerate(peaks)]
            path = " ".join(f"{px},{py:.1f}" for px, py in points)
            svg.append(f'<polyline fill="none" stroke="{color}" stroke-linejoin="round" stroke-width="3" points="{path}"/>')
            for px, py in points:
                svg.append(f'<circle cx="{px}" cy="{py:.1f}" r="3.5" fill="{color}"/>')
        for t in (1, 4, 7, 10, 14):
            svg.append(f'<text x="{left+(t-1)*29}" y="393" fill="#bbc6d6" text-anchor="middle" font-size="14">{t}</text>')
        a, b = summary["base"], summary["arm"]
        svg.append(f'<text x="{x}" y="429" font-size="16">{summary["pairs"]} pairs  ·  Correct {a["right"]} → {b["right"]} of {a["turns"]}  ·  {a["seconds"]}s → {b["seconds"]}s</text>')
    svg.append('''<text x="38" y="466" fill="#bbc6d6" font-size="14">Different modules and scales. Cost uses reported usage at project rates. Review only. See the editing baseline below.</text></g></svg>''')
    return "\n".join(svg)


if __name__ == "__main__":
    (ROOT / "charts/long-sessions.svg").write_text(chart() + "\n")
