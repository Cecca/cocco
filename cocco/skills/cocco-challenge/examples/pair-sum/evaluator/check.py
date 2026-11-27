#!/usr/bin/env python3
"""Pair sum checker: accepts any valid pair, not only the reference's.

    check.py <actual_output> <expected_output> <test_input>

The expected output is the reference solution's answer. It is used only to
know whether a pair exists at all; the student's pair is checked against the
test input itself, which is why the checker reads the input.

Prints one JSON object: {"score": 0 or 1, "message": "..."}.
"""

import json
import sys


def read(path: str) -> str:
    # The student's output may be anything at all, invalid UTF-8 included.
    with open(path, encoding="utf-8", errors="replace") as handle:
        return handle.read()


def evaluate(actual: str, expected: str, test_input: str) -> tuple[float, str]:
    # The input and the expected output are ours, so they are trusted.
    numbers = test_input.split()
    n, t = int(numbers[0]), int(numbers[1])
    values = [int(x) for x in numbers[2:2 + n]]
    solvable = expected.split() != ["-1"]

    # The student's output is not: every way it can be wrong ends in a
    # score of 0 and a message, never in an exception.
    tokens = actual.split()
    if not tokens:
        return 0.0, "The output is empty."
    if tokens == ["-1"]:
        if solvable:
            return 0.0, "You printed -1, but a pair exists."
        return 1.0, ""
    if len(tokens) != 2:
        return 0.0, "Expected two positions, or -1, on one line."
    try:
        i, j = int(tokens[0]), int(tokens[1])
    except ValueError:
        return 0.0, "The output is not two integers."
    if not solvable:
        return 0.0, "No pair exists here: the answer is -1."
    if not 1 <= i < j <= n:
        return 0.0, f"Positions must satisfy 1 <= i < j <= {n}."
    if values[i - 1] + values[j - 1] != t:
        return 0.0, f"a[{i}] + a[{j}] is {values[i - 1] + values[j - 1]}, not {t}."
    return 1.0, ""


if __name__ == "__main__":
    actual_path, expected_path, input_path = sys.argv[1:4]
    score, message = evaluate(read(actual_path), read(expected_path), read(input_path))
    print(json.dumps({"score": score, "message": message}))
