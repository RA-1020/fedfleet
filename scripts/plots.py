"""Figures for D2 and D4 from the results store (task 14.7).

    pip install -e ".[analysis]"          # matplotlib
    python scripts/plots.py               # writes results/figures/*.svg
    python scripts/plots.py --only e6

Each figure reads only files in results/ (see scripts/results.py), so every figure can be traced
to a manifest with the files' SHA-256 and the git commit they came from.

  e6.svg       E6 capacity strategies: VM minutes per strategy and each request's wait, one
               panel pair per demand pattern (results/e6/*/e6-*.json).
  chaos.svg    Recovery after each chaos drill: when the aggregator, the sites and the first new
               round came back (results/chaos/*/chaos-drills.json).
  scaling.svg  Simulated sites against round time, upload per round and final accuracy
               (results/loadgen/*/loadgen-*.json).
SVG is written without a timestamp, so an unchanged figure gives an unchanged file.
"""

from __future__ import annotations

import argparse
import json
import statistics
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STORE = ROOT / "results"
OUT = STORE / "figures"
STRATEGIES = ("always-on", "lag", "lead")
COLOURS = {"always-on": "#5b6770", "lag": "#c8553d", "lead": "#2a7f62"}
MARKERS = {"aggregator back": "s", "all sites online": "^", "resumed": "D", "first new round": "o",
           "pod Ready": "v", "site reconnected": "P"}
MILESTONE_COLOURS = {"aggregator back": "#4c72b0", "all sites online": "#dd8452", "resumed": "#8172b3",
                     "first new round": "#c44e52", "pod Ready": "#55a868", "site reconnected": "#937860"}


def _plt():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.rcParams.update({"svg.hashsalt": "fedfleet", "font.size": 9, "axes.spines.top": False,
                         "axes.spines.right": False})
    return plt


def _save(fig, name: str, out: Path) -> Path:
    out.mkdir(parents=True, exist_ok=True)
    path = out / name
    fig.savefig(path, format="svg", bbox_inches="tight", metadata={"Date": None})
    return path


def load_e6(store: Path = STORE) -> list[dict]:
    return [json.loads(p.read_text()) for p in sorted(store.glob("e6/*/e6-*.json"))]


def e6_summary(results: list[dict]) -> dict:
    """{pattern: {strategy: {"tags": [...], "vm_minutes": [...], "waits": [...], "missed": n, "requests": n}}}"""
    out: dict = {}
    for r in results:
        s = out.setdefault(r.get("pattern", "steady"), {}).setdefault(
            r["strategy"], {"tags": [], "vm_minutes": [], "waits": [], "missed": 0, "requests": 0})
        s["tags"].append(r["tag"])
        s["vm_minutes"].append(r["vm_minutes"])
        for q in r["requests"]:
            s["requests"] += 1
            if q.get("wait_s") is not None:
                s["waits"].append(q["wait_s"])
            s["missed"] += bool(q.get("missed_deadline"))
    return out


def plot_e6(store: Path = STORE, out: Path = OUT) -> Path | None:
    results = load_e6(store)
    if not results:
        return None
    summary = e6_summary(results)
    deadline = results[0].get("deadline_s", 60)
    plt = _plt()
    patterns = sorted(summary, key=lambda p: (p != "steady", p))
    fig, axes = plt.subplots(len(patterns), 2, figsize=(10, 3.4 * len(patterns)), squeeze=False)
    for row, pattern in enumerate(patterns):
        strat = [s for s in STRATEGIES if s in summary[pattern]]
        ax = axes[row][0]
        means = [statistics.mean(summary[pattern][s]["vm_minutes"]) for s in strat]
        ax.bar(strat, means, color=[COLOURS[s] for s in strat])
        for i, s in enumerate(strat):
            vals = summary[pattern][s]["vm_minutes"]
            ax.scatter([i] * len(vals), vals, color="black", s=12, zorder=3)
            ax.annotate(f"{means[i]:.1f}", (i, means[i]), ha="center", va="bottom", xytext=(0, 3),
                        textcoords="offset points")
        runs = max(len(summary[pattern][s]["vm_minutes"]) for s in strat)
        ax.set_title(f"{pattern.capitalize()} demand: VM minutes")
        ax.set_ylabel(f"VM minutes (bar = mean of {runs} run{'s' if runs > 1 else ''}, dots = runs)")
        ax = axes[row][1]
        for i, s in enumerate(strat):
            w = summary[pattern][s]["waits"]
            ax.scatter([i + (j % 5 - 2) * 0.05 for j in range(len(w))], w, color=COLOURS[s], s=18)
            m, n = summary[pattern][s]["missed"], summary[pattern][s]["requests"]
            ax.annotate(f"{m}/{n} missed", (i, max(w) if w else 0), ha="center", va="bottom",
                        xytext=(0, 5), textcoords="offset points")
        ax.axhline(deadline, color="grey", linestyle="--", linewidth=1)
        ax.text(len(strat) - 0.5, deadline, f"deadline {deadline} s", va="bottom", ha="right", color="grey")
        ax.set_xticks(range(len(strat)), strat)
        ax.set_xlim(-0.5, len(strat) - 0.5)
        ax.set_title(f"{pattern.capitalize()} demand: wait per request")
        ax.set_ylabel("seconds from request to run start")
    fig.tight_layout()
    path = _save(fig, "e6.svg", out)
    plt.close(fig)
    return path


def load_chaos(store: Path = STORE) -> list[dict]:
    drills = []
    for p in sorted(store.glob("chaos/*/chaos-drills.json")):
        drills += json.loads(p.read_text())["drills"]
    return drills


def plot_chaos(store: Path = STORE, out: Path = OUT) -> Path | None:
    drills = load_chaos(store)
    if not drills:
        return None
    plt = _plt()
    fig, ax = plt.subplots(figsize=(9, 0.5 * len(drills) + 1.4))
    seen = set()
    for y, d in enumerate(reversed(drills)):
        for name, vals in d["milestones"].items():
            mean = statistics.mean(vals)
            label = name if name not in seen else None
            seen.add(name)
            if len(vals) > 1:
                ax.hlines(y, min(vals), max(vals), color="grey", linewidth=2, alpha=0.6)
            colour = MILESTONE_COLOURS.get(name, "black")
            ax.scatter([mean], [y], marker=MARKERS.get(name, "o"), s=45, label=label, zorder=3,
                       facecolors="white" if d.get("mean_only") else colour, edgecolors=colour, linewidths=1.5)
    ax.set_yticks(range(len(drills)), [d["name"] if d["platform"] in d["name"] or "Chaos Mesh" in d["name"]
                                       else f"{d['name']} ({d['platform']})" for d in reversed(drills)])
    ax.set_xlabel("seconds after the fault (site cuts: after the heal); marker = mean, line = range")
    ax.set_title("Recovery after chaos drills, 23 to 30 November 2026 (hollow = only a mean was kept)")
    ax.legend(loc="lower right", frameon=False)
    ax.grid(axis="x", alpha=0.3)
    fig.tight_layout()
    path = _save(fig, "chaos.svg", out)
    plt.close(fig)
    return path


def load_scaling(store: Path = STORE) -> list[dict]:
    steps = []
    for p in sorted(store.glob("loadgen/*/loadgen-*.json")):
        doc = json.loads(p.read_text())
        for s in doc.get("steps", []):
            rounds = s.get("rounds") or []
            if not rounds:
                continue
            accs = [r["global_acc"] for r in rounds if r.get("global_acc") is not None]
            steps.append({"tag": doc.get("tag"), "engine": doc.get("engine"), "clients": s["clients"],
                          "synthetic": doc.get("data", "synthetic") == "synthetic",
                          "round_s": statistics.mean(r["train_round_seconds"] for r in rounds),
                          "up_kb": statistics.mean((r.get("bytes_up") or 0) for r in rounds) / 1024,
                          "final_acc": accs[-1] if accs else None,
                          "replied": min(r.get("nodes_replied", 0) for r in rounds)})
    return sorted(steps, key=lambda s: (s["tag"] or "", s["clients"]))


def plot_scaling(store: Path = STORE, out: Path = OUT) -> Path | None:
    steps = load_scaling(store)
    if not steps:
        return None
    plt = _plt()
    fig, axes = plt.subplots(1, 3, figsize=(11, 3.3))
    for tag in sorted({s["tag"] for s in steps}):
        ss = [s for s in steps if s["tag"] == tag]
        x = [s["clients"] for s in ss]
        engine = "simulation" if ss[0]["engine"] == "sim" else "processes"
        label = f"{tag} ({engine}, {'synthetic' if ss[0]['synthetic'] else 'real'} data)"
        axes[0].plot(x, [s["round_s"] for s in ss], marker="o", label=label)
        axes[1].plot(x, [s["up_kb"] for s in ss], marker="o", label=label)
        # Accuracy on synthetic data means nothing, so only real-data runs are drawn there.
        acc = [(s["clients"], s["final_acc"]) for s in ss if s["final_acc"] is not None and not s["synthetic"]]
        if acc:
            axes[2].plot(*zip(*acc), marker="o", label=label, color=axes[0].lines[-1].get_color())
    for ax, title, unit in ((axes[0], "Mean round time", "seconds"),
                            (axes[1], "Upload per round, all sites", "KB"),
                            (axes[2], "Accuracy after the last round (real data)", "accuracy")):
        ax.set_title(title)
        ax.set_xlabel("sites (log scale)")
        ax.set_ylabel(unit)
        ax.set_xscale("log")
        ticks = sorted({s["clients"] for s in steps})
        ax.set_xticks(ticks, [str(t) for t in ticks])
        ax.minorticks_off()
        ax.grid(alpha=0.3)
    axes[0].legend(frameon=False, fontsize=7)
    # Keep at least 0.1 of accuracy on the axis, so a 1-point difference does not fill the panel.
    lo, hi = axes[2].get_ylim()
    if hi - lo < 0.1:
        mid = (lo + hi) / 2
        axes[2].set_ylim(mid - 0.05, mid + 0.05)
    fig.tight_layout()
    path = _save(fig, "scaling.svg", out)
    plt.close(fig)
    return path


FIGURES = {"e6": plot_e6, "chaos": plot_chaos, "scaling": plot_scaling}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--only", choices=sorted(FIGURES))
    a = p.parse_args()
    for name, fn in FIGURES.items():
        if a.only and name != a.only:
            continue
        path = fn()
        print(f"{name}: {path.relative_to(ROOT) if path else 'no results in the store yet'}")


if __name__ == "__main__":
    main()
