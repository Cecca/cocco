"""The agent skills teachers download: zips of `cocco/skills/<name>/`.

A skill is a directory of plain text an AI coding agent reads (`SKILL.md` and
whatever it points at), shipped inside the package and handed out zipped under
its own name, so it unzips straight into a skills directory
(`~/.claude/skills/`). `test_exercise_skill.py` and `test_challenge_skill.py`
hold each one to the code it describes.
"""

import io
import zipfile
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response

from cocco.web.access import CurrentUser

router = APIRouter()

SKILLS_DIR = Path(__file__).resolve().parent.parent / "skills"

EXERCISE_SKILL_NAME = "cocco-exercises"
CHALLENGE_SKILL_NAME = "cocco-challenge"

# The names a request is matched against. Only a key of this tuple is ever
# joined onto `SKILLS_DIR`, so the path segment can never become a path.
SKILLS = (EXERCISE_SKILL_NAME, CHALLENGE_SKILL_NAME)

# Left out of the zip: what running an example's scripts, or a test that
# does, leaves behind in a source checkout.
_SKIPPED_PARTS = {"__pycache__", "tests"}


def skill_dir(name: str) -> Path:
    if name not in SKILLS:
        raise KeyError(name)
    return SKILLS_DIR / name


@router.get("/skills/{name}.zip")
async def get_skill(name: str, user: CurrentUser):
    """A skill, as a zip of its directory.

    Behind sign-in only, like every route: the formats are no secret, and a
    teacher may want one before any course of theirs exists. A few kilobytes of
    source tree, plain on disk like the bundled evaluators, so it is built in
    memory rather than streamed the way a stored file is.
    """
    try:
        root = skill_dir(name)
    except KeyError:
        raise HTTPException(status_code=404) from None
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(root.rglob("*")):
            relative = path.relative_to(root)
            if path.is_file() and not _SKIPPED_PARTS & set(relative.parts):
                archive.write(path, f"{name}/{relative}")
    return Response(
        content=buffer.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{name}.zip"'},
    )
