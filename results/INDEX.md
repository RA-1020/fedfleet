# Results store

Written by `python scripts/results.py index`; do not edit by hand. Each folder holds an
experiment run's result files and a manifest.json with their SHA-256, the git commit and
the parameters. `python scripts/results.py verify` checks them.

| Kind | Tag | Added (UTC) | Commit | Files | Note |
|---|---|---|---|---|---|
| chaos | drills-nov | 2026-12-01T18:03:25Z | 02a59ef | [chaos-drills.json](chaos/drills-nov/chaos-drills.json) | Recovery timings of the chaos drills, 23-30 Nov 2026, transcribed from the project notes |
| d3 | dec12 | 2026-12-12T17:25:05Z | 4d91afc | [d3-dec12.json](d3/dec12/d3-dec12.json), [d3-dec12.md](d3/dec12/d3-dec12.md) | D3 3.3 load levels, 12 Dec 2026: low/stress before fixes (14:36, 14:39); after k3s fix + #129 (14:59, 15:02); final with #130 (normal 15:44, peak 15:51, stress 15:28, low 15:58) |
| e6 | a | 2026-12-01T18:11:26Z | 8ffb5b9 | [e6-always-on-a.json](e6/a/e6-always-on-a.json), [e6-lag-a.json](e6/a/e6-lag-a.json), [e6-lead-a.json](e6/a/e6-lead-a.json) | E6 steady demand, first repetition |
| e6 | b | 2026-12-01T18:11:34Z | 8ffb5b9 (uncommitted changes) | [e6-always-on-b.json](e6/b/e6-always-on-b.json), [e6-lag-b.json](e6/b/e6-lag-b.json), [e6-lead-b.json](e6/b/e6-lead-b.json) | E6 steady demand, second repetition |
| e6 | s1 | 2026-12-01T18:11:38Z | 8ffb5b9 (uncommitted changes) | [e6-always-on-s1.json](e6/s1/e6-always-on-s1.json), [e6-lag-s1.json](e6/s1/e6-lag-s1.json), [e6-lead-s1.json](e6/s1/e6-lead-s1.json) | E6 spike demand |
| loadgen | mac-a | 2026-12-01T18:11:42Z | 8ffb5b9 (uncommitted changes) | [loadgen-mac-a.json](loadgen/mac-a/loadgen-mac-a.json) | Load generator, real processes on the Mac |
| loadgen | sim-a | 2026-12-01T18:11:46Z | 8ffb5b9 (uncommitted changes) | [loadgen-sim-a.json](loadgen/sim-a/loadgen-sim-a.json) | Simulation, synthetic data |
| loadgen | sim-real-a | 2026-12-01T18:11:51Z | 8ffb5b9 (uncommitted changes) | [loadgen-sim-real-a.json](loadgen/sim-real-a/loadgen-sim-real-a.json) | Simulation, real data (14.3) |
