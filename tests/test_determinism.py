import json
import os
import pathlib
import subprocess
import sys

from gfms.lab.world import World

ROOT = pathlib.Path(__file__).resolve().parents[1]
SEED = 20_261_202
DAYS = 15


def test_same_seed_same_digests_in_process() -> None:
    first = World(SEED).run(DAYS)
    second = World(SEED).run(DAYS)
    assert first == second


def test_different_seed_diverges() -> None:
    first = World(SEED).run(DAYS)
    second = World(SEED + 1).run(DAYS)
    assert first != second


def test_digests_are_stable_shape() -> None:
    digests = World(SEED).run(3)
    assert len(digests) == 3
    assert all(len(d) == 64 for d in digests)
    assert len(set(digests)) == 3


def _run_in_subprocess(seed: int) -> list[str]:
    code = (
        "import json, sys;"
        "from gfms.lab.world import World;"
        f"print(json.dumps(World({seed}).run({DAYS})))"
    )
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT / "src")
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(result.stdout)


def test_two_independent_processes_agree() -> None:
    assert _run_in_subprocess(SEED) == _run_in_subprocess(SEED)
