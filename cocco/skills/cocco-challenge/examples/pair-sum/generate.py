#!/usr/bin/env python3
"""Generate the test cases of the pair-sum challenge.

    python3 generate.py

Writes every input into tests/, runs the reference solution on it to produce
the expected output, and checks that tests/ and challenge.toml agree. Run it
again after any change: every case has its own seed, so the files come out
byte for byte the same unless the code changed.

This file sits at the top of the challenge folder, beside challenge.toml:
`cocco push` sends only challenge.toml, README.md, tests/, evaluator/ and
references/, so it never reaches the server. Keep it in git with the rest.
"""

import random
import subprocess
import sys
import time
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent
TESTS = ROOT / "tests"
REFERENCE = ROOT / "references" / "solution.py"

MAX_N = 200_000
MAX_VALUE = 10**9


def fmt(n: int, t: int, values: list[int]) -> str:
    """The input format the statement promises, final newline included."""
    assert len(values) == n and 2 <= n <= MAX_N
    assert all(-MAX_VALUE <= v <= MAX_VALUE for v in values)
    return f"{n} {t}\n{' '.join(map(str, values))}\n"


def planted(rng: random.Random, n: int, low: int, high: int) -> str:
    """Random values, and a target that two random positions reach."""
    values = [rng.randint(low, high) for _ in range(n)]
    i, j = rng.sample(range(n), 2)
    return fmt(n, values[i] + values[j], values)


def impossible(rng: random.Random, n: int, high: int) -> str:
    """Even values and an odd target: no pair can work."""
    values = [2 * rng.randint(-high // 2, high // 2) for _ in range(n)]
    return fmt(n, 2 * rng.randint(-high // 2, high // 2) + 1, values)


def last_two(rng: random.Random, n: int) -> str:
    """Only the last two positions work: a solution that stops early fails."""
    values = [2 * rng.randint(0, 2 * 10**8) for _ in range(n - 2)]
    values += [999_999_999, 999_999_997]
    return fmt(n, values[-1] + values[-2], values)


# One entry per test case, in the order of the [[testcase]] blocks in
# challenge.toml: (input file stem, seed -> input text). Samples first, then
# small hand-checkable cases, edge cases, and the large ones last. The samples
# are the examples in README.md, written out literally.
CASES = [
    ("01-sample", lambda rng: "5 9\n2 7 11 15 7\n"),
    ("02-sample", lambda rng: "3 100\n1 2 3\n"),
    ("03-small", lambda rng: planted(rng, 10, -20, 20)),
    ("04-small-none", lambda rng: impossible(rng, 10, 20)),
    ("05-two-elements", lambda rng: fmt(2, -7, [-3, -4])),
    ("06-all-equal", lambda rng: fmt(1000, 10, [5] * 1000)),
    ("07-extremes", lambda rng: fmt(4, 2 * MAX_VALUE, [-MAX_VALUE, 0, MAX_VALUE, MAX_VALUE])),
    ("08-large", lambda rng: planted(rng, MAX_N, -MAX_VALUE, MAX_VALUE)),
    ("09-large-none", lambda rng: impossible(rng, MAX_N, MAX_VALUE)),
    ("10-large-last", lambda rng: last_two(rng, MAX_N)),
]


def solve(input_path: Path) -> tuple[str, float]:
    """The reference solution's output on one input, and how long it took."""
    with open(input_path, "rb") as stdin:
        started = time.perf_counter()
        result = subprocess.run(
            [sys.executable, str(REFERENCE)], stdin=stdin, capture_output=True, check=True
        )
    return result.stdout.decode(), time.perf_counter() - started


def check_manifest(written: list[str]) -> list[str]:
    """What disagrees between tests/ and challenge.toml, one line each."""
    manifest = tomllib.loads((ROOT / "challenge.toml").read_text())
    blocks = manifest.get("testcase", [])
    named = {block[key] for block in blocks for key in ("input", "expected_output")}
    active = [block["input"] for block in blocks if block.get("is_active", True)]
    problems = []
    expected = [f"tests/{stem}.in" for stem in written]
    if active != expected:
        problems.append(f"active [[testcase]] inputs are {active}, generated {expected}")
    for path in sorted(TESTS.iterdir()):
        if f"tests/{path.name}" not in named:
            problems.append(f"tests/{path.name} is not named in challenge.toml")
    for name in sorted(named):
        if not (ROOT / name).is_file():
            problems.append(f"{name} is named in challenge.toml but missing")
    return problems


def main() -> int:
    TESTS.mkdir(exist_ok=True)
    for seed, (stem, make) in enumerate(CASES):
        input_path = TESTS / f"{stem}.in"
        input_path.write_text(make(random.Random(seed)))
        output, elapsed = solve(input_path)
        (TESTS / f"{stem}.out").write_text(output)
        size = input_path.stat().st_size
        print(f"{stem:<18} {size:>10} bytes  {elapsed:6.2f}s  -> {output.strip()[:30]}")

    problems = check_manifest([stem for stem, _ in CASES])
    for problem in problems:
        print(f"problem: {problem}", file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
