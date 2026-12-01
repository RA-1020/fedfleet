# Results

Experiment results with a manifest per run (task 14.1), and the figures drawn from them (14.7).

- `results/<kind>/<tag>/`: the result files of one experiment run, plus `manifest.json` with each
  file's SHA-256, the git commit it was added at, the parameters and where it came from.
- `INDEX.md`: the table of everything stored, written by `python scripts/results.py index`.
- `figures/`: SVG figures written by `python scripts/plots.py` (needs `pip install -e ".[analysis]"`).

Add a run after it finishes, for example an E6 repetition:

```
python scripts/results.py add e6 b logs/e6-always-on-b.json logs/e6-lag-b.json logs/e6-lead-b.json \
  --param pattern=steady --source "scripts/e6_run.py, tag b" --note "E6 steady, second repetition"
python scripts/plots.py
```

`add` refuses files with credentials or public IP addresses and replaces the home folder with `~`.
`python scripts/results.py verify` checks every file against its manifest (CI runs it through the tests).
Raw logs stay out of git (`logs/` is ignored); the store keeps the summaries the scripts write.
