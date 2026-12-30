class Transfusion < Formula
  desc "Local, sub-millisecond, prompt-cache-aware LLM proxy for AI coding agents"
  homepage "https://monabji.github.io/blood-transfusion/"
  version "0.2.0"
  license "Apache-2.0"

  on_linux do
    if Hardware::CPU.arm?
      url "https://github.com/monabji/blood-transfusion/releases/download/v0.2.0/transfusion-v0.2.0-linux-aarch64.tar.gz"
      sha256 "2453a38cb2c9e54fcbffb3e28bf253ea7c2094b8ae08f0edb1c126630159f860"
    else
      url "https://github.com/monabji/blood-transfusion/releases/download/v0.2.0/transfusion-v0.2.0-linux-x86_64.tar.gz"
      sha256 "14a7d0b3cc6d2a7d5f46121fef5bef20c95d49b56ed2ff7c9308ab9be506b1cf"
    end
  end

  def install
    bin.install "transfusion"
  end

  test do
    assert_match "transfusion", shell_output("#{bin}/transfusion --version")
  end
end
