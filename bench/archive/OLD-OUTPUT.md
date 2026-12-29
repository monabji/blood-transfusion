# Leaving old command output out of Codex requests: no gain, not shipped

An agent sends its whole conversation again with every step, so output it read 50 steps ago is paid for 50 times. The idea was to save command output that is at least 8 steps old to local files and leave it out of later Codex requests, with its first and last lines, a command that prints the rest, and a reminder of how to search the files.

Each cut makes the provider read the text after it again at full price. So a cut was made only once re-reading the old output had cost as much as the cut would.

## Live bug fixes

GPT-6 Luna at medium effort fixed real bugs in five Python projects on December 29, 2026, with up to eight bugs in one conversation. Both arms got the same bugs in the same order. The filtered arm was stopped early.

| | Nothing removed | Old output removed |
|---|---:|---:|
| Bugs fixed | 38 of 39 | 31 of 35 |
| The 24 bugs in the three projects both arms finished | 24 | 23 |
| Requests for those 24 | 165 | 191 |
| Input tokens for those 24 | 7.88M | 5.74M |
| Cost at Astra prices for those 24 | $6.06 | $6.15 |

Input fell by 27%, but the agent needed 16% more requests and more of its input was read at full price, so nothing was saved.

All four failures came in turns with a cut. One of those bugs also failed with nothing removed, and in two others the agent had tried wrong fixes before the cut. The sample is too small to prove that cuts cause failures. In each of them, though, the cut took away source or test code of the bug the agent was still working on.

An earlier version with a limit of 12 steps fixed 22 of 23, against 23 of 23 with nothing removed, and also saved nothing.

## Replays

Recorded Codex runs were replayed request by request, billed at published prices with a simulated prompt cache.

| Runs | Before | After | Change |
|---|---:|---:|---:|
| 34 on GPT-6.3 Astra | $191.25 | $181.07 | -5.3% |
| 79 on GPT-6 Luna | $2.75 | $2.61 | -5.3% |

The best run cost 16.4% less and the worst 8.2% more. A replay repeats the recorded steps, so it cannot show the extra steps an agent takes when text is missing. That is why it looked better than the live runs.

- **Upper limit:** removing the same output for free would save about 18% on the longest Astra runs.
- **Safer rules:** never touching output from the task in progress saved 0% to 4%.
- **An earlier mistake:** the first replays charged double above 272,000 tokens, which is Astra's published price, and showed much larger savings. None of the 6,277 recorded requests was that long, because Codex shortens a conversation before that.

## Finding removed text again

Luna at low effort ran 45 to 50 commands that each printed data once, then answered ten questions about it. Runs that stopped early are left out. These tests used the limit of 12 steps.

| Version | Correct of 10 |
|---|---|
| Nothing removed | 10, 10, 10, 10, 10, 10 |
| Files named by hash, note that says where the file is | 10, 10, 10, 7, 5, 2, 1 |
| The same, with a short reminder | 8, 8, 7, 5, 4, 4 |
| One folder per conversation, files named by step, reminder with one search command | 10, 10, 10, 10, 10, 10, 10, 10 |

An agent that is told to look things up can find them. An agent in the middle of a fix often doesn't notice that it should.

The [patch](results/old-output/old-output.patch) and the [result of every fix](results/old-output/luna-fixes.jsonl) are saved. The patch is against the tree that includes the cache lifetime work.
