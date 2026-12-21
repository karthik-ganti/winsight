# Tab attribution with the WinSight browser extension (FR-A19)

Each trial: a separate browser instance with the extension, 5-8 tabs on different local sites,
one of them a harmless miner-like page (Web Workers), the rest idle or light decoys, sometimes a
second idle tab of the miner's site. WinSight names the tab(s) of the busiest tab process,
then closes that tab through the extension. Without the extension the agent can only say
"Edge tab process" (no site).

| Placement | Trials | Right site named | Busiest process = miner | One tab named | Close OK | Only that tab closed | CPU before -> after (% of PC) | Median close time |
|---|---|---|---|---|---|---|---|---|
| background | 6 | 100% | 100% | 100% | 100% | 100% | 16.4 -> 0.0 | 0.63 s |
| window | 6 | 100% | 100% | 100% | 100% | 100% | 17.1 -> 0.0 | 0.44 s |
| foreground | 6 | 100% | 100% | 100% | 100% | 100% | 15.7 -> 0.0 | 0.62 s |
| all | 18 | 100% | 100% | 100% | 100% | 100% | 16.4 -> 0.0 | 0.62 s |

Trials with errors: 0 of 18.

Examples of what WinSight said:

- background: "127.0.0.11 (hidden tab)" (miner 127.0.0.11, 17.4% CPU)
- window: "127.0.0.5 (tab)" (miner 127.0.0.5, 16.9% CPU)
- foreground: "127.0.0.37 (tab)" (miner 127.0.0.37, 16.3% CPU)
- background: "127.0.0.42 (hidden tab)" (miner 127.0.0.42, 16.0% CPU)
- window: "127.0.0.37 (tab)" (miner 127.0.0.37, 16.8% CPU)
- foreground: "127.0.0.38 (tab)" (miner 127.0.0.38, 15.9% CPU)

Notes and limits:

- The mapping is exact (the browser's frame process id equals the tab process's
  `--renderer-client-id`), so naming is right whenever the busiest process hosts one tab. The real
  limit is a process shared by several tabs of the same site: then WinSight names the site and
  says how many tabs share it, but cannot split the load between them. In these trials a second
  tab of the miner's site always got its own process.
- "window" trials: the browser did not keep the second window minimised (it was placed off-screen),
  so the tab is reported as visible, not hidden.
- Load inside a page's Web Workers counts towards its tab process, so worker-based miners are covered.
- Extension background workers run in separate "extension" processes; the extension cannot name
  those, so they stay labelled "Chrome extension".
