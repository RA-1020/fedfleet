"""E6 driver: VM minutes inside the measurement window, from the controller's vm_power events."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import e6_run  # noqa: E402


def ev(t, power):
    return {"t": t, "event": "vm_power", "power": power}


def test_always_up_counts_whole_window():
    assert e6_run.vm_minutes([ev(0, "running")], 600, 1200) == 10.0


def test_up_and_down_inside_window():
    events = [ev(0, "deallocated"), ev(700, "starting"), ev(770, "running"), ev(1000, "deallocating"),
              ev(1060, "deallocated")]
    assert e6_run.vm_minutes(events, 600, 1800) == 5.0        # 700 -> 1000


def test_up_before_window_and_still_up_at_end():
    events = [ev(100, "running"), ev(900, "deallocating"), ev(1500, "starting")]
    assert e6_run.vm_minutes(events, 600, 1800) == 10.0       # 600-900 and 1500-1800


def test_never_up():
    assert e6_run.vm_minutes([ev(0, "deallocated")], 600, 1800) == 0.0
    assert e6_run.vm_minutes([], 600, 1800) == 0.0


def test_steady_times():
    assert e6_run.request_times(100, "steady", 3, 600) == [100, 700, 1300]


def test_spike_times_two_bursts_of_three():
    assert e6_run.request_times(0, "spike", 6, 1200, burst=3, gap=240) == [0, 240, 480, 1200, 1440, 1680]


def test_spike_uneven_last_burst():
    assert e6_run.request_times(0, "spike", 4, 1000, burst=3, gap=200) == [0, 200, 400, 1000]
