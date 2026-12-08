"""Local differential privacy (dp-mode = "local", WBS 7.2): noise at each site, none at the
aggregator, epsilon per site. Same simulated three-site grid as test_strategy_dp.py."""
import json
import math
import tempfile
from pathlib import Path

import numpy as np

from test_strategy_dp import START, SilentGrid, flat, run  # noqa: E402  (sets up sys.path and stubs)

from flwr.app import Array, ArrayRecord, MetricRecord  # noqa: E402

from fedfleet.comms import (CommsFedAvg, accounting_params, affordable_releases,  # noqa: E402
                            new_accountant, round_event)
from fedfleet.compress import add_gaussian_noise  # noqa: E402

LOCAL = {"noise_multiplier": 1.0, "clip_norm": 1.0, "sites": 3, "delta": 1e-5, "mode": "local"}


def _eps(dp, releases):
    acc = new_accountant(dp)
    acc.compose(round_event(dp), releases)
    return acc.get_privacy_spent().epsilon


def test_local_event_is_unit_sensitivity_gaussian_at_half_the_multiplier():
    # Noise std z*C on an update whose two possible values lie up to 2C apart: multiplier z/2.
    assert accounting_params(LOCAL) == (0.5, 1)
    assert accounting_params({**LOCAL, "mode": "central"}) == (1.0, 3)
    # Cross-check against Google's dp_accounting directly (the library behind Flower's accountant).
    import dp_accounting
    from dp_accounting import rdp
    ref = rdp.RdpAccountant()
    ref.compose(dp_accounting.GaussianDpEvent(0.5), 5)
    assert math.isclose(_eps(LOCAL, 5), ref.get_epsilon(1e-5), rel_tol=1e-9)


def test_local_epsilon_is_larger_than_central_at_the_same_multiplier():
    # Same z: the site's own noise is z*C against a 2C sensitivity, while the aggregator's
    # central noise is z*C/n on a mean that one site moves by C/n. Local costs more epsilon.
    central = {**LOCAL, "mode": "central"}
    assert _eps(LOCAL, 5) > _eps(central, 5)


def test_noise_has_the_requested_std_and_does_not_follow_the_training_seed():
    import torch
    arr = ArrayRecord({"w": Array(np.zeros(200_000, np.float32))})
    torch.manual_seed(0)
    a = add_gaussian_noise(arr, 0.3)["w"].numpy()
    torch.manual_seed(0)
    b = add_gaussian_noise(arr, 0.3)["w"].numpy()
    assert a.dtype == np.float32
    assert abs(a.std() - 0.3) < 0.003 and abs(a.mean()) < 0.003
    assert not np.array_equal(a, b)          # fresh OS entropy each time, not torch's seed
    assert np.array_equal(add_gaussian_noise(arr, 0.0)["w"].numpy(), arr["w"].numpy())


def test_aggregator_adds_no_noise_and_averages_with_equal_weights():
    # The fake sites send their clipped updates; with local DP the aggregate must be exactly
    # the equal-weight mean of what arrived (the noise is the sites' job).
    _, rows, saved = run(dp=LOCAL, clip=1.0, rounds=1)
    plain, _, _ = run(dp={**LOCAL, "noise_multiplier": 0.0, "mode": "central"}, clip=1.0, rounds=1)
    assert np.allclose(flat(saved[0]), flat(plain.arrays), atol=1e-6)
    row = rows[-1]["dp"]
    assert row["mode"] == "local" and row["releases"] == 1
    assert math.isclose(row["epsilon"], _eps(LOCAL, 1), rel_tol=1e-9)


def test_local_epsilon_grows_per_round_and_matches_the_budget_forecast():
    _, rows, _ = run(dp=LOCAL, clip=1.0, rounds=3)
    eps = [r["dp"]["epsilon"] for r in rows if "dp" in r]
    assert all(math.isclose(e, _eps(LOCAL, k), rel_tol=1e-9) for k, e in enumerate(eps, 1))
    k, now, after = affordable_releases(LOCAL, None, eps[1] + 1e-9, 5)
    assert (k, now) == (2, 0.0) and math.isclose(after, eps[1], rel_tol=1e-9)
    print(f"   local epsilon per site after 1, 2, 3 rounds (z 1): {', '.join(f'{e:.2f}' for e in eps)}")


def test_a_skipped_round_still_spends_local_privacy():
    # Round 2: only node 13 replies and min_replies is 2, so the round is not aggregated. Under
    # local DP node 13 has still sent its noised update to the aggregator: that is a release.
    d = Path(tempfile.mkdtemp())
    s = CommsFedAvg(metrics_dir=str(d), head_only=True, dp=LOCAL, fraction_evaluate=0.0,
                    fraction_train=1.0, min_replies=2, min_train_nodes=2, min_evaluate_nodes=2,
                    min_available_nodes=2)
    s._checkpoint = lambda rnd, arrays: None
    s.start(grid=SilentGrid({2: {13}}), initial_arrays=START, num_rounds=3, timeout=5,
            evaluate_fn=lambda r, a: (s.log_global(r, 0.5, 1.0), MetricRecord({"acc": 0.5}))[1])
    rows = [json.loads(line) for line in (d / "rounds.jsonl").read_text().splitlines()]
    rows = [r for r in rows if "train_round_seconds" in r]
    assert [r["aggregated"] for r in rows] == [True, False, True]
    assert [r["dp"]["releases"] for r in rows] == [1, 2, 3]


def test_local_ledger_resumes():
    keep = []
    run(dp=LOCAL, clip=1.0, rounds=2, keep=keep)
    ledger = json.loads(keep[0].dp_state_json())
    _, rows, _ = run(dp=LOCAL, clip=1.0, rounds=1, dp_state=ledger, offset=2)
    assert rows[-1]["round"] == 3 and rows[-1]["dp"]["releases"] == 3
    assert math.isclose(rows[-1]["dp"]["epsilon"], _eps(LOCAL, 3), rel_tol=1e-9)
