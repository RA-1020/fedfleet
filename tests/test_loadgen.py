"""Load generator (8.4): process-tree accounting and the memory figures it relies on."""
import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location("loadgen", Path(__file__).resolve().parents[1] / "scripts" / "loadgen.py")
loadgen = importlib.util.module_from_spec(spec)
spec.loader.exec_module(loadgen)


def test_tree_sums_a_process_and_all_descendants():
    # pid: (ppid, rss MB, cpu%)
    table = {10: (1, 100.0, 5.0), 11: (10, 50.0, 2.0), 12: (11, 25.0, 1.0), 20: (1, 999.0, 50.0)}
    assert loadgen.tree(table, 10) == (175.0, 8.0)
    assert loadgen.tree(table, 20) == (999.0, 50.0)
    assert loadgen.tree(table, 99) == (0.0, 0.0)


def test_memory_readings_are_positive_and_consistent():
    total, used = loadgen.total_mem_mb(), loadgen.used_mem_mb()
    assert total > 0
    assert 0 < used <= total
