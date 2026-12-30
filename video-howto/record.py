#!/usr/bin/env python3
"""Plays a scripted session on the real `transfusion demo` app in tmux and saves every screen change.
usage: record.py WORKDIR   (WORKDIR/home must hold an installed transfusion; nothing outside it is touched)"""
import json, os, subprocess, sys, time

W = os.path.abspath(sys.argv[1])
H = f"{W}/home"
tm = lambda *a: subprocess.run(["tmux", "-L", "howto", "-f", "/dev/null", *a], capture_output=True, text=True).stdout
os.makedirs(f"{H}/run", mode=0o700, exist_ok=True)
with open(f"{W}/run.sh", "w") as f:
    f.write(f"export HOME={H} CLAUDE_CONFIG_DIR={H}/claude CODEX_HOME={H}/codex XDG_CONFIG_HOME={H}/config "
            f"TRANSFUSION_HOME={H}/tf XDG_RUNTIME_DIR={H}/run TERM=xterm-256color COLORTERM=truecolor\n"
            f"unset TMUX\nexec {H}/.local/bin/transfusion demo\n")

# (time the cursor arrives, column, row, what happens there, caption)
S = [
    (0.0, 70, 33, None, "The first time, it starts switched off"),
    (3.6, 28, 18, "click", "Turn it on with one click"),
    (6.4, 28, 18, None, None),
    (9.0, 30, 27, "click", "Choose how much to filter"),
    (11.6, 30, 26, "click", None),
    (14.2, 35, 2, "click", "Vitals shows what you saved today"),
    (19.6, 44, 2, "click", "Requests lists every message"),
    (22.4, 30, 8, "click", None),
    (24.4, 30, 8, "Enter", "See what your agent sent, and what the AI got"),
    (30.6, 75, 20, "Escape", None),
    (32.0, 55, 2, "click", "Charts shows your savings over time"),
    (35.0, 99, 19, "click", None),
    (38.2, 28, 2, "click", "Done. New Claude Code and Codex sessions are filtered"),
]
END = 41.5
ease = lambda x: x * x * (3 - 2 * x)

def pos(t):
    for (ta, xa, ya, *_), (tb, xb, yb, *_) in zip(S, S[1:]):
        if ta <= t < tb:
            start = max(ta + 0.25, tb - 1.1)          # rest, then travel
            k = ease(min(1, max(0, (t - start) / (tb - 0.12 - start))))
            return xa + (xb - xa) * k, ya + (yb - ya) * k
    return S[-1][1], S[-1][2]

def mouse(code, c, r, end="M"):
    tm("send-keys", "-t", "t", "-l", f"\033[<{code};{round(c)};{round(r)}{end}")

tm("kill-server")
tm("new-session", "-d", "-s", "t", "-x", "118", "-y", "33", f"sh {W}/run.sh")
time.sleep(2.5)
# The demo starts switched on; a first run starts off in safe mode, so set that up before recording.
mouse(0, 30, 25); mouse(0, 30, 25, "m"); time.sleep(0.5)
mouse(0, 28, 18); mouse(0, 28, 18, "m"); time.sleep(6)
assert "Transfusion is off" in tm("capture-pane", "-t", "t", "-p"), "could not switch the demo off"
frames, todo, last, hover = [], [s for s in S if s[3]], None, None
t0 = time.monotonic()
n, picked = 0, False
while (t := time.monotonic() - t0) < END:
    if not picked and t >= S[7][0] - 1.1:
        # New requests keep arriving, so pick a row that had something filtered out just before moving to it.
        lines = tm("capture-pane", "-t", "t", "-p").split("\n")
        row = next(i + 1 for i in range(8, len(lines)) if "\u2022" in lines[i][:14])
        for i in (7, 8):
            new = (S[i][0], S[i][1], row, S[i][3], S[i][4])
            todo[todo.index(S[i])] = new
            S[i] = new
        picked = True
    while todo and t >= todo[0][0]:
        _, c, r, what, _ = todo.pop(0)
        if what == "click":
            mouse(0, c, r); mouse(0, c, r, "m")
        else:
            tm("send-keys", "-t", "t", what)
    c, r = pos(t)
    if (cell := (round(c), round(r))) != hover:
        hover = cell
        mouse(35, c, r)
    s = tm("capture-pane", "-t", "t", "-e", "-p")
    if s != last:
        frames.append([round(t, 3), s]); last = s
    n += 1
    time.sleep(max(0, n / 30 - (time.monotonic() - t0)))
assert "Transfusion is on" in tm("capture-pane", "-t", "t", "-p"), "did not end switched on"
tm("kill-server")
json.dump({"end": END, "steps": S, "frames": frames}, open(f"{W}/tui.json", "w"))
print(len(frames), "screens over", END, "s")
