"""The challenge-writing skill teachers download, tested by import and by run.

The skill is prose about `transfer.py` and the evaluator contract, and prose
drifts: these tests hold it to the code. Its example folder must parse as a
manifest, its generator must write exactly the files that manifest names, and
its evaluator must honour the contract on every generated case. Every manifest
key, ranking, visibility, bundled evaluator and language must be named in it.
"""

import io
import json
import shutil
import subprocess
import sys
import zipfile

import pytest
from sqlalchemy import insert

from cocco.evaluators import BUNDLED
from cocco.languages import extension_to_language, load_languages
from cocco.model import LeaderboardRanking, ReferenceVisibility, User
from cocco.schema import EvaluatorResult
from cocco.transfer import (
    EVALUATOR_DIR,
    MANIFEST_NAME,
    REFERENCES_DIR,
    STATEMENT_NAME,
    TESTS_DIR,
    parse_manifest,
)
from cocco.web import skills
from cocco.web.skills import CHALLENGE_SKILL_NAME, SKILLS, skill_dir

SKILL_DIR = skill_dir(CHALLENGE_SKILL_NAME)
SKILL = (SKILL_DIR / "SKILL.md").read_text()
EXAMPLE = SKILL_DIR / "examples" / "pair-sum"

EXTENSION_TO_LANGUAGE = extension_to_language(load_languages())

MANIFEST_KEYS = [
    "title", "ranking", "score_threshold", "max_time_s", "max_memory_mb",
    "max_threads", "evaluator", "visible_from",
    # [[testcase]]
    "input", "expected_output", "is_sample", "is_active",
    # [[reference]]
    "file", "label", "visibility",
]


TEACHER = "alice@unipd.it"


@pytest.fixture
def teacher(db):
    """Somebody to sign in as: the skills need no course, only an account."""
    with db.begin() as conn:
        conn.execute(
            insert(User).values(
                email=TEACHER, nickname="teacher", image=b"", image_mime="image/svg+xml"
            )
        )
    return TEACHER


def _manifest():
    return parse_manifest(
        (EXAMPLE / MANIFEST_NAME).read_text(), known_extensions=EXTENSION_TO_LANGUAGE
    )


@pytest.fixture(scope="module")
def generated(tmp_path_factory):
    """The example folder, copied out of the package and generated."""
    folder = tmp_path_factory.mktemp("skill") / "pair-sum"
    shutil.copytree(EXAMPLE, folder, ignore=shutil.ignore_patterns(TESTS_DIR, "__pycache__"))
    result = subprocess.run(
        [sys.executable, "-I", "-B", str(folder / "generate.py")],
        capture_output=True, text=True, timeout=120, check=False,
    )
    assert result.returncode == 0, result.stderr
    return folder


def _evaluate(folder, actual, expected, test_input) -> EvaluatorResult:
    result = subprocess.run(
        [sys.executable, "-I", "-B", str(folder / _manifest().evaluator),
         str(actual), str(expected), str(test_input)],
        capture_output=True, text=True, timeout=30, check=False,
    )
    assert result.returncode == 0, result.stderr
    return EvaluatorResult.model_validate(json.loads(result.stdout))


def test_the_skill_is_named_after_its_directory():
    assert CHALLENGE_SKILL_NAME in SKILLS
    front_matter = SKILL.split("---")[1]
    assert f"name: {CHALLENGE_SKILL_NAME}\n" in front_matter
    assert "description: " in front_matter


def test_the_skill_names_its_example():
    assert "examples/pair-sum/" in SKILL
    for name in ("generate.py", "evaluator/check.py"):
        assert f"examples/pair-sum/{name}" in SKILL


@pytest.mark.parametrize("key", MANIFEST_KEYS)
def test_every_manifest_key_is_documented(key):
    assert f"\n{key} = " in SKILL or f"`{key}`" in SKILL


@pytest.mark.parametrize("value", [*LeaderboardRanking, *ReferenceVisibility], ids=str)
def test_every_ranking_and_visibility_is_documented(value):
    assert f"`{value.value}`" in SKILL


@pytest.mark.parametrize("filename", BUNDLED)
def test_every_bundled_evaluator_is_documented(filename):
    assert f"`{filename}`" in SKILL


@pytest.mark.parametrize("language", load_languages())
def test_every_language_is_documented(language):
    assert f"**`{language}`**" in SKILL


@pytest.mark.parametrize("extension", EXTENSION_TO_LANGUAGE)
def test_every_extension_is_documented(extension):
    assert f"`.{extension}`" in SKILL


def test_the_example_manifest_parses():
    manifest = _manifest()
    assert manifest.evaluator == f"{EVALUATOR_DIR}/check.py"
    assert (EXAMPLE / manifest.evaluator).is_file()
    assert (EXAMPLE / STATEMENT_NAME).is_file()
    for reference in manifest.references:
        assert (EXAMPLE / reference.file).is_file()
    # The threshold the skill recommends: every test right, at 1 point each.
    active = [tc for tc in manifest.testcases if tc.is_active]
    assert manifest.score_threshold == len(active)


def test_the_example_holds_nothing_a_push_would_refuse():
    named = {reference.file_name for reference in _manifest().references}
    assert {p.name for p in (EXAMPLE / REFERENCES_DIR).iterdir()} == named


def test_the_generator_writes_exactly_the_named_files(generated):
    manifest = _manifest()
    named = {
        path.split("/")[-1]
        for tc in manifest.testcases
        for path in (tc.input, tc.expected_output)
    }
    assert {p.name for p in (generated / TESTS_DIR).iterdir()} == named


def test_the_generator_is_deterministic(generated, tmp_path):
    again = tmp_path / "again"
    shutil.copytree(generated, again)
    shutil.rmtree(again / TESTS_DIR)
    subprocess.run(
        [sys.executable, "-I", "-B", str(again / "generate.py")],
        capture_output=True, check=True, timeout=120,
    )
    for path in (generated / TESTS_DIR).iterdir():
        assert (again / TESTS_DIR / path.name).read_bytes() == path.read_bytes(), path.name


def test_the_samples_are_the_statements_examples(generated):
    statement = (EXAMPLE / STATEMENT_NAME).read_text()
    for tc in _manifest().testcases:
        if tc.is_sample:
            assert (generated / tc.input).read_text() in statement
            assert (generated / tc.expected_output).read_text() in statement


def test_the_evaluator_accepts_the_reference_on_every_case(generated):
    for tc in _manifest().testcases:
        expected = generated / tc.expected_output
        result = _evaluate(generated, expected, expected, generated / tc.input)
        assert result.score == 1.0, (tc.input, result.message)


@pytest.mark.parametrize(
    "output, score",
    [
        (b"1 5\n", 1.0),           # another valid pair
        (b"2 1\n", 0.0),           # i > j
        (b"1 3\n", 0.0),           # a real pair, the wrong sum
        (b"-1\n", 0.0),            # a pair exists
        (b"", 0.0),
        (b"1 2 3\n", 0.0),
        (b"one two\n", 0.0),
        (b"\xff\xfe\x00", 0.0),
        (b"1 99999999999999999999\n", 0.0),
    ],
)
def test_the_evaluator_survives_any_output(generated, tmp_path, output, score):
    actual = tmp_path / "actual"
    actual.write_bytes(output)
    sample = generated / TESTS_DIR
    result = _evaluate(
        generated, actual, sample / "01-sample.out", sample / "01-sample.in"
    )
    assert result.score == score
    if score == 0.0:
        assert result.message


def test_the_naive_reference_agrees_on_the_small_cases(generated):
    for tc in _manifest().testcases:
        if (generated / tc.input).stat().st_size > 10_000:
            continue
        with open(generated / tc.input, "rb") as stdin:
            naive = subprocess.run(
                [sys.executable, "-I", str(generated / REFERENCES_DIR / "naive.py")],
                stdin=stdin, capture_output=True, check=True,
            )
        actual = generated / "naive.out"
        actual.write_bytes(naive.stdout)
        result = _evaluate(generated, actual, generated / tc.expected_output, generated / tc.input)
        assert result.score == 1.0, (tc.input, result.message)


async def test_the_skill_downloads_as_a_zip_of_its_directory(
    make_client, teacher, monkeypatch, tmp_path
):
    # A copy with what running the example leaves behind in a source checkout:
    # a generated tests/ and a __pycache__, neither of which may ship.
    root = tmp_path / "skills"
    shutil.copytree(SKILL_DIR, root / CHALLENGE_SKILL_NAME)
    for leftover in (f"{TESTS_DIR}/01-sample.in", "__pycache__/check.cpython-313.pyc"):
        path = root / CHALLENGE_SKILL_NAME / "examples" / "pair-sum" / leftover
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x")
    monkeypatch.setattr(skills, "SKILLS_DIR", root)

    client = make_client(as_=teacher)
    response = client.get(f"/skills/{CHALLENGE_SKILL_NAME}.zip")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/zip"
    assert (
        response.headers["content-disposition"]
        == f'attachment; filename="{CHALLENGE_SKILL_NAME}.zip"'
    )
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        names = set(archive.namelist())
        skill = archive.read(f"{CHALLENGE_SKILL_NAME}/SKILL.md").decode()
    prefix = f"{CHALLENGE_SKILL_NAME}/examples/pair-sum"
    assert {
        f"{CHALLENGE_SKILL_NAME}/SKILL.md",
        f"{prefix}/challenge.toml",
        f"{prefix}/README.md",
        f"{prefix}/generate.py",
        f"{prefix}/evaluator/check.py",
        f"{prefix}/references/solution.py",
        f"{prefix}/references/naive.py",
    } == names
    assert skill.startswith(f"---\nname: {CHALLENGE_SKILL_NAME}\n")


async def test_an_unknown_skill_is_404(make_client, teacher):
    client = make_client(as_=teacher)
    # Only a name in `SKILLS` is ever joined onto the directory.
    for name in ("nope", "cocco", "examples", "Cocco-Challenge"):
        assert client.get(f"/skills/{name}.zip").status_code == 404


async def test_the_skill_is_behind_sign_in(make_client, db):
    client = make_client()
    response = client.get(f"/skills/{CHALLENGE_SKILL_NAME}.zip", follow_redirects=False)
    assert response.status_code != 200
