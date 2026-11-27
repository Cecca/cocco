---
name: cocco-challenge
description: Write a cocco challenge - the folder (challenge.toml, README.md statement, tests/, optional evaluator/ and references/) a teacher pushes to cocco with `cocco push`, plus a Python generate.py that writes the test inputs and computes the expected outputs, and a custom evaluator when exact match is not enough. Use when asked to create, extend, port or fix a cocco challenge, its test cases, its test generator or its evaluator.
---

# Writing a cocco challenge

A cocco challenge is one programming problem: a statement, a list of test cases, an
evaluator that scores each run, and the sandbox limits. Students hand in one source file; the
judge runs it once per test case, feeding the test's input file on standard input, and the
evaluator turns what it printed into a score. A submission's score is the **sum** over the
test cases.

On disk a challenge is a **folder**, the same one `cocco pull` produces and `cocco push`
sends:

```text
pair-sum/
  challenge.toml        settings and the ordered list of test cases     (pushed)
  README.md             the statement, in Markdown                      (pushed)
  tests/                every test file, flat, no subdirectories        (pushed)
  evaluator/check.py    only for a custom evaluator                     (pushed)
  references/sol.py     reference solutions, one file each              (pushed)
  generate.py           writes tests/ - yours, never sent to the server
```

`cocco push` sends exactly `challenge.toml`, `README.md` and the files directly inside
`tests/`, `evaluator/` and `references/`. Anything else at the top of the folder
(`generate.py`, notes, a `.gitignore`) stays local, and a pull leaves it alone, so the
generator lives beside the manifest and goes into git with the rest.

A complete worked example is in `examples/pair-sum/`: read it before writing your own. It has
two samples taken from the statement, generated small, edge and large cases, a custom
evaluator that accepts any valid answer, and two references (fast and naive).

## Workflow

1. **Read the request.** Note the problem, the language(s) the students will use, their
   level, and anything said about limits, scoring or samples. If it is silent on details,
   choose sensibly rather than asking: 10-20 test cases, 2 public samples, exact match unless
   the problem has several right answers, 2 s and 256 MB, threshold = number of tests.
2. **Write `README.md`**, the statement (see *The statement*).
3. **Write a reference solution** in `references/`, in Python unless asked otherwise. It is
   what computes every expected output, so it must be right: keep it simple and obviously
   correct, and check it by hand on the samples. If a slow-but-sure solution is easy, write
   that too and compare the two on the small tests.
4. **Write `generate.py`** (see *The test generator*) and run it: `python3 generate.py`.
5. **Choose the evaluator** (see *Evaluators*). Write one in `evaluator/` only when the
   bundled ones do not fit, and test it (see *Testing an evaluator*).
6. **Write `challenge.toml`** (see *The manifest*), with one `[[testcase]]` block per
   generated case, in the generator's order.
7. **Check everything** against the checklist at the end, running the generator, the
   references and the evaluator as described.
8. **Tell the teacher** what you wrote: the problem in one line, the test cases in groups
   (samples, edge cases, large), the evaluator and why, the limits and the threshold. Then how
   to load it: create the challenge on the web first (**New challenge** on the course page;
   any title and statement, the push replaces them), note its id from the URL or `cocco ls`,
   and from inside the folder run `cocco push <id> .` (with `COCCO_URL` and `COCCO_TOKEN` set;
   see the **The command line** page in cocco's docs). A push never creates a challenge.
   The challenge stays hidden until they publish it in the editor, and they should submit a
   reference from **View as student** (or look at the **Reference solutions** card, where
   pushed references are graded) before publishing.

When the folder came from `cocco pull`, keep what is there: edit the files in place, keep the
`.cocco/` directory, and push with plain `cocco push` from inside it.

## The manifest: `challenge.toml`

```toml
title = "Pair sum"                     # required: how the challenge is listed
ranking = "running_time"               # required: "running_time" or "total_score"
score_threshold = 10.0                 # optional: score needed to pass; absent = none
max_time_s = 2.0                       # required: CPU seconds per test case
max_memory_mb = 256.0                  # required: memory per run, interpreter included
max_threads = 1                        # required: processes/threads per run
evaluator = "evaluator/check.py"       # optional: absent = exact match
visible_from = 2026-11-09T09:00:00+01:00   # optional: absent = hidden

[[testcase]]                           # one block per test case, run in this order
input = "tests/01-sample.in"           # required; the test case's identity
expected_output = "tests/01-sample.out" # required
is_sample = true                       # optional, default false: students can download it
is_active = true                       # optional, default true: false = retired

[[reference]]                          # optional, one per reference solution
file = "references/solution.py"        # required; extension gives the language
label = "Hash map, O(n)"               # optional, default the file name
visibility = "results"                 # optional, default "hidden"
```

Rules worth knowing by heart:

- **The keys are exactly these.** `title`, `ranking`, `max_time_s`, `max_memory_mb` and
  `max_threads` are required; limits must be positive and `max_threads` an integer.
  `score_threshold` and `visible_from` are optional, and leaving one out is a real value
  (no threshold; hidden). There is no key for the course, the challenge id or its position.
- **`ranking`**: `running_time` ranks passing submissions by total running time (fastest
  first); `total_score` by score, ties to the faster one. It changes only the students'
  leaderboard.
- **`score_threshold`**: a submission below it is "failed" and stays off the leaderboard.
  With 0/1 per test (exact match and the bundled evaluators), set it to the number of active
  test cases to require everything right, or lower to allow partial credit to count. Update it
  whenever you add or retire test cases.
- **`visible_from`**: leave it out. The teacher publishes from the editor; set it only when
  asked for an opening time, as a TOML date-time with an offset.
- **Every path is a bare file name directly inside its directory**: `tests/01.in`, never
  `tests/small/01.in`, `./tests/01.in` or `../x`. Names use letters, digits, `.`, `-` and
  `_`, with no leading dot; anything else is refused.
- **Every file name in `tests/` is distinct across the whole challenge**, inputs and outputs
  together, retired cases included. Pair them by stem: `07-large.in` / `07-large.out`.
- **Every file in `tests/` and `references/` must be named by a block**, and every named file
  must exist. A stray file (a leftover, a dotfile, a generator) makes the push refuse.
- **Block order is execution and display order.** Put the samples first, then small to large.
  Students see test numbers in this order.
- **A test case is identified by its input file name.** Renaming an input replaces the test
  case. Removing a block retires the case if anything was graded on it and deletes it
  otherwise; on a pulled challenge with submissions, prefer `is_active = false` to deleting a
  block, and keep its files.
- **`is_sample = true`** makes both files downloadable from the challenge page, and shows the
  student their full output and the evaluator's message on that test. On every other test
  they see only verdict, score, time and memory. Two or three samples, small, ideally the
  examples printed in the statement.
- **`[[reference]]`**: `visibility` is `hidden` (staff only), `results` (a marked row on the
  leaderboard with its time) or `source` (also a link to its code). The file name must be
  unique among references, and its extension must be one of the languages below. References
  are graded by the judge after the push, like a student's submission.
- **The push checks everything first**: if anything is wrong, nothing changes. A push may
  carry 256 MB in total, each test file at most 32 MB, before compression.

## The statement: `README.md`

Markdown, shown on the challenge page. Headings, lists, tables, code blocks and inline code
render; **there is no LaTeX/math rendering**, so write `a[i]`, `n ≤ 200 000`, `10⁹`, not
`$a_i$`. Include, in this order:

- the task, in plain words;
- **Input**: the exact format, line by line, and the constraints (ranges of every value). The
  generator must never exceed them;
- **Output**: the exact format. Say what to print when there is no answer, and whether any of
  several answers is accepted (that needs a custom evaluator);
- **Examples**: the samples, as plain code blocks (no language), each with a sentence when it
  is not obvious;
- optionally **Scoring**, when partial credit or the threshold needs explaining.

Do not restate the limits or attach the samples: the page shows the limits as badges and lists
the public samples for download. Programs read standard input and write standard output, so
never mention files or prompts; whatever the program prints is what gets evaluated.

## The test generator: `generate.py`

Never type test files by hand beyond the tiny samples, and never write an expected output by
hand: **the generator writes every input and computes every expected output by running the
reference solution.** A computed output cannot have a typo, and regenerating after a fix is
one command. Follow `examples/pair-sum/generate.py`; its shape is:

```python
ROOT = Path(__file__).resolve().parent      # works from any working directory
TESTS = ROOT / "tests"
REFERENCE = ROOT / "references" / "solution.py"

def fmt(...) -> str: ...                    # the one place the input format is written,
                                            # asserting the statement's constraints
def planted(rng, n, ...) -> str: ...        # one function per kind of case

CASES = [                                   # (file stem, rng -> input text), in manifest order
    ("01-sample", lambda rng: "5 9\n2 7 11 15 7\n"),
    ("03-small",  lambda rng: planted(rng, 10, -20, 20)),
    ...
]

def main():
    for seed, (stem, make) in enumerate(CASES):
        write tests/<stem>.in from make(random.Random(seed))
        run the reference on it -> tests/<stem>.out
        print stem, size, the reference's time and the start of its answer
    check that challenge.toml names exactly these files, in this order
```

Rules:

- **Deterministic.** Each case gets its own `random.Random(seed)`, never the global `random`
  module, the time or `hash()`. Running it twice must give identical files, so a re-push
  changes nothing that did not change. Adding a case at the end must not change the others.
- **Plain standard library** (`random`, `subprocess`, `pathlib`, `tomllib`), Python 3.11+, run
  as `python3 generate.py` from anywhere.
- **Outputs come from the reference**, run as a subprocess on the input file
  (`[sys.executable, "references/solution.py"]`; for C/C++ compile it first with
  `g++ -O2 -std=c++17` / `gcc -O2 -std=c17`, the judge's own flags). `check=True`, so a
  crashing reference stops the generator instead of writing an empty output.
- **Exactly the statement's format**: single spaces, `\n` line endings, a final newline, no
  trailing spaces. Assert the constraints in `fmt` so a generator bug fails here and not in a
  student's program.
- **Cover the problem, one idea per case**, named after it (`04-small-none`,
  `06-all-equal`): the samples; small cases a student can debug by hand; each edge case (the
  minimum size, the empty answer, duplicates, negatives, extremes of every range, overflow of
  32-bit integers where it matters, the answer at the very beginning and at the very end);
  random medium cases; and large cases at the maximum size that separate the intended
  complexity from a naive one. Mix answer kinds (found / not found) across sizes.
- **Plant answers you know** (pick the positions, then set the target), rather than hoping
  random data has one, and build "no answer" cases by construction (parity, ranges).
- **Size the large cases with the limits**: they must fit 32 MB per file and 256 MB in all,
  and the reference must run well within `max_time_s` (aim for under a third of it in the
  language students use; Python is slow at reading megabytes). If the naive solution should
  fail, it must be clearly too slow at the maximum size, not borderline.
- **Write only into `tests/`, only files the manifest names.** The generator's own name must
  not be `tests/...`. If you remove a case, delete its files (or, on a challenge with graded
  submissions, keep them and mark the block `is_active = false`).
- **Check the manifest at the end** and exit non-zero on a mismatch, as the example's
  `check_manifest` does.

## Evaluators

The evaluator runs once per test case, after the student's program finished within the
limits (a timeout, out-of-memory or crash scores 0 without reaching it). Choose in this order:

1. **Exact match** (no `evaluator` key): the output equals the expected output, ignoring only
   whitespace at the very start and end. 1 or 0. Right for any problem with one correct
   output. Prefer making the output unique (in the statement: "print the smallest", "sorted
   in increasing order", "rounded to 2 decimals") over writing an evaluator.
2. **A bundled evaluator**, copied into the challenge from the editor (**Start from a bundled
   evaluator**), or written into `evaluator/` from the same source:
   - `equality.py`: exact match, the default;
   - `diff.py`: the fraction of expected lines present unchanged, with the diff as message.
     Partial credit;
   - `accuracy.py`: one label per line, the fraction that match. Classification;
   - `f1.py`: one label per line, macro-averaged F1. Imbalanced classification.
3. **A custom evaluator** in `evaluator/`, when there are several correct outputs (any valid
   pair, any shortest path, any valid ordering), numbers that only need to be close, a
   construction to verify against the input, or partial credit with a custom metric.

### The contract

```text
evaluator <actual_output> <expected_output> <test_input>
```

- Three **file paths** as arguments: what the student printed, the test's expected output
  file, the test's input file. Standard input is empty; the file names mean nothing.
- Print **exactly one JSON object** on standard output and exit 0:
  `{"score": 1.0, "message": "shown with the result"}`.
  - `score` is a finite number (no `NaN`/`Infinity`), higher is better, summed over the test
    cases. Keep it 0..1 per test unless the teacher asks otherwise, so the threshold stays
    "number of tests".
  - `message` is optional; students see it **only on public samples** (staff always). Explain
    what is wrong in one line, and never paste the whole expected output into it.
  - Other keys are ignored. Debug output goes to standard error.
- **A wrong answer is score 0 with exit 0.** Exiting non-zero, crashing, printing anything but
  one JSON object, taking more than 10 s or 1 GB all mean "the evaluator broke": the test gets
  `evaluator_error` and 0.
- It runs in the same sandbox as submissions, with no network and nothing but its three files.
  Python evaluators may use numpy; everything else is standard library only.

### Writing one

Follow `examples/pair-sum/evaluator/check.py`, and the bundled ones' shape:

```python
import json
import sys

def read(path):
    with open(path, encoding="utf-8", errors="replace") as handle:
        return handle.read()

def evaluate(actual: str, expected: str, test_input: str) -> tuple[float, str]:
    ...
    return 1.0, ""

if __name__ == "__main__":
    actual_path, expected_path, input_path = sys.argv[1:4]
    score, message = evaluate(read(actual_path), read(expected_path), read(input_path))
    print(json.dumps({"score": score, "message": message}))
```

- **Trust the input and the expected output, never the student's output.** It can be empty,
  huge, not UTF-8, have extra lines, words where numbers belong, out-of-range indices. Every
  such case returns `0.0` and a message; none may raise. Open it with `errors="replace"`, use
  `split()` rather than exact line positions unless the format demands it, and wrap `int()` /
  `float()` in `try`.
- **Verify against the input when answers can differ**: re-check the student's answer
  (`a[i] + a[j] == t`, the path uses real edges and has the right length, the ordering
  respects every constraint) instead of comparing with the reference's answer. Use the
  expected output for what is unique (whether an answer exists, the optimal value).
- **Floating point**: compare with an absolute or relative tolerance stated in the statement
  (`abs(a - e) <= 1e-6 * max(1, abs(e))`), reject `nan`/`inf` from the student with
  `math.isfinite`.
- **Be fast**: linear in the output and input size. It runs once per test case on every
  submission.
- A C, C++ or Java evaluator works the same way (`argv[1..3]`, or `args[0..2]` in Java, with
  the file named after its public class); it is compiled with the judge's flags. Prefer
  Python unless the check is too slow in it.

### Testing an evaluator

Before handing it over, run it locally on every test case:

```bash
for f in tests/*.in; do
  o="${f%.in}.out"
  python3 evaluator/check.py "$o" "$o" "$f"     # the reference's own answer: score 1
done
```

then on wrong outputs you write by hand for one sample: an empty file, a wrong answer, a
correct-but-different answer (must score 1), garbage bytes (`printf '\xff\xfe'`), too many
tokens. Each must print one JSON object and exit 0.

## Languages

Students submit, and evaluators and references may be written, in any of these; the
extension decides the language:

- **`python`**: `.py` (Python 3; numpy available to evaluators)
- **`c`**: `.c` (`gcc -O2 -std=c17 -Wall ... -lm`)
- **`cpp`**: `.cpp`, `.cc`, `.cxx` (`g++ -O2 -std=c++17`)
- **`java`**: `.java` (file named after its public class)

The statement does not need to name a language unless the teacher restricts it; cocco does not
enforce one. When students will use Python, size the limits for Python: a Python reference
must pass the largest test comfortably.

## Checklist

- [ ] `challenge.toml` parses (`python3 -c "import tomllib; tomllib.load(open('challenge.toml','rb'))"`),
      has every required key, and nothing else at the top level.
- [ ] `python3 generate.py` runs, prints sensible answers, and reports no mismatch; running it
      twice changes no file (`git diff` or a checksum).
- [ ] Every file in `tests/` and `references/` is named in the manifest, flat, with a plain
      name; no stray files there.
- [ ] Samples come first, match the statement's examples exactly, and are `is_sample = true`.
- [ ] The inputs respect every constraint in the statement; there are edge cases and
      maximum-size cases.
- [ ] Every reference runs on the largest test well within `max_time_s`, in the language the
      students use; a naive solution, if the statement says it should fail, is clearly too
      slow.
- [ ] The evaluator (if any) scores 1 on every reference output, 0 on wrong ones, never
      crashes, and prints exactly one JSON object.
- [ ] `score_threshold` equals the number of active test cases (for 0/1 scoring), or what the
      teacher asked for.
- [ ] The statement has Input, Output and Examples sections, no LaTeX, and states every
      constraint the tests rely on.
- [ ] You told the teacher how to create the challenge and push the folder.
