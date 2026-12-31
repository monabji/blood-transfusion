"""Generate Formula/transfusion.rb from a release tag and SHA256SUMS.txt."""

import sys
from pathlib import Path

REPO = "monabji/blood-transfusion"
ASSETS = (
    "darwin-aarch64",
    "linux-aarch64",
    "linux-x86_64",
)


def parse_sums(path: Path) -> dict[str, str]:
    sums: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        parts = line.strip().split()
        if len(parts) < 2:
            continue
        digest, name = parts[0], parts[1].lstrip("*")
        sums[name] = digest
    return sums


def render_formula(tag: str, sums: dict[str, str]) -> str:
    version = tag.removeprefix("v")
    url_base = f"https://github.com/{REPO}/releases/download/{tag}"

    missing = []
    sha = {}
    for target in ASSETS:
        name = f"transfusion-{tag}-{target}.tar.gz"
        if name not in sums:
            missing.append(name)
        else:
            sha[target] = sums[name]
    if missing:
        raise SystemExit(f"Missing checksums for: {', '.join(missing)}")

    return f'''class Transfusion < Formula
  desc "Local, sub-millisecond, prompt-cache-aware LLM proxy for AI coding agents"
  homepage "https://monabji.github.io/blood-transfusion/"
  version "{version}"
  license "Apache-2.0"

  on_macos do
    if Hardware::CPU.arm?
      url "{url_base}/transfusion-{tag}-darwin-aarch64.tar.gz"
      sha256 "{sha["darwin-aarch64"]}"
    end
  end

  on_linux do
    if Hardware::CPU.arm?
      url "{url_base}/transfusion-{tag}-linux-aarch64.tar.gz"
      sha256 "{sha["linux-aarch64"]}"
    else
      url "{url_base}/transfusion-{tag}-linux-x86_64.tar.gz"
      sha256 "{sha["linux-x86_64"]}"
    end
  end

  def install
    bin.install "transfusion"
  end

  test do
    assert_match "transfusion", shell_output("#{{bin}}/transfusion --version")
  end
end
'''


def main() -> None:
    if len(sys.argv) != 4:
        raise SystemExit("Usage: generate-formula.py TAG SHA256SUMS_PATH OUT_PATH")
    tag, sums_path, out_path = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])
    out_path.write_text(render_formula(tag, parse_sums(sums_path)), encoding="utf-8")


if __name__ == "__main__":
    main()
