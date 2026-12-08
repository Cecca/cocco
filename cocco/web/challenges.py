"""The challenge page and everything on it: submissions, leaderboard, standings, regrading."""

import logging
import os
from typing import Annotated

from fastapi import (
    APIRouter,
    File,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
)

from cocco.model import OutcomeEnum
from cocco.repository.challenges import (
    count_running_submissions,
    insert_submission,
    query_challenge,
    query_challenge_course_id,
    query_challenge_leaderboard,
    query_challenge_ranking,
    query_challenge_score_threshold,
    query_challenge_standings,
    query_sample_testcase,
    query_submission,
    query_submission_outcomes,
    query_user_submissions,
    regrade_challenge,
)
from cocco.repository.courses import (
    query_user_role,
)
from cocco.repository.lifecycle import (
    delete_student_submission,
    query_effective_archived_at,
)
from cocco.repository.users import (
    query_user,
)
from cocco.web import (
    core,
)
from cocco.web.access import (
    ChallengeEditor,
    ChallengeMember,
    ChallengeViewer,
    CurrentUser,
    authorize_submission,
    authorize_submission_delete,
)
from cocco.web.core import (
    EDITOR_ROLES,
    EXTENSION_TO_LANGUAGE,
    MAX_UPLOAD_BYTES,
    DBDep,
    _stored_file_download,
)
from cocco.web.templating import (
    templates,
)

router = APIRouter()
logger = logging.getLogger(__name__)


# Fields of an outcome that are free text produced by the run rather than by the
# judge's own bookkeeping. `stdout`/`stderr` are the submitted program's output,
# and `message` comes from the challenge's evaluator, which has just read both
# the hidden input and the expected output - the bundled diff.py puts the
# expected output in it verbatim. On a hidden test case all three would hand a
# student the test data, so they are only shown for samples, or to course staff.
_OUTCOME_FREE_TEXT = ("message", "stdout", "stderr")


def visible_outcomes(outcomes, is_staff: bool):
    """The outcomes as this viewer may see them.

    The verdict, the score and the resource usage are always shown - a student
    has to know which test failed. Only the free text is redacted, and only on
    test cases that are not public samples.
    """
    if is_staff:
        return outcomes
    return [
        outcome
        if outcome["is_sample"]
        else {**outcome, **{field: None for field in _OUTCOME_FREE_TEXT}}
        for outcome in outcomes
    ]


def outcome_passed(outcome: dict) -> bool:
    """Whether one test passed: it ran to the end (`success`) and scored above
    zero. `success` alone is "ran and was scored", so a wrong answer is a
    `success` with score 0, and a missing score is a failure.

    The Python twin of `_test_passed` in `cocco/repository/rules.py`; presentation
    only, never stored."""
    return outcome["outcome"] == OutcomeEnum.success.value and (
        outcome["score"] or 0
    ) > 0


# The verdicts a summary counts besides pass and "ran, scored zero", in the
# order a page lists them.
_FAILURE_VERDICTS = (
    OutcomeEnum.timeout,
    OutcomeEnum.out_of_memory,
    OutcomeEnum.runtime_error,
    OutcomeEnum.evaluator_error,
    OutcomeEnum.judge_internal_error,
    OutcomeEnum.compile_failure,
)


def summarize_outcomes(outcomes) -> dict:
    """Counts for the tiles above the results table: `n_tests`, `n_passed`,
    `n_zero` (ran, scored zero or less) and `verdicts`, the `(name, count)` of
    every other verdict that occurs, in `_FAILURE_VERDICTS` order."""
    n_passed = sum(1 for outcome in outcomes if outcome_passed(outcome))
    n_zero = sum(
        1
        for outcome in outcomes
        if outcome["outcome"] == OutcomeEnum.success.value
        and not outcome_passed(outcome)
    )
    verdicts = []
    for verdict in _FAILURE_VERDICTS:
        count = sum(1 for outcome in outcomes if outcome["outcome"] == verdict.value)
        if count:
            verdicts.append((verdict.value, count))
    return {
        "n_tests": len(outcomes),
        "n_passed": n_passed,
        "n_zero": n_zero,
        "verdicts": verdicts,
    }


def results_context(outcomes) -> dict:
    """What `f-submission-results.jinja` reads besides the submission: the
    outcomes, each row paired with whether it passed (so the template holds no
    rule), and the summary. One function for the page and the polled fragment,
    so the two can't drift."""
    return {
        "outcomes": outcomes,
        "rows": [(outcome, outcome_passed(outcome)) for outcome in outcomes],
        "summary": summarize_outcomes(outcomes),
    }


@router.get("/courses/{course_id}/{challenge_id}")
async def get_challenge(
    course_id: int,
    challenge_id: int,
    request: Request,
    db: DBDep,
    user: CurrentUser,
    role: ChallengeViewer,
    as_: Annotated[str | None, Query(alias="as")] = None,
):
    """The challenge, in whichever of its two views fits the viewer.

    Course staff get `challenge-staff.jinja`: the statement plus the whole
    class's standings, and no submit form. `?as=student` gives them the page a
    student sees, which is the only way to check how the statement reads.

    Enrollment is the gate: a challenge belongs to the class it was set for.
    """
    challenge = await query_challenge(db, user_id=user.id, challenge_id=challenge_id)
    if challenge is None:
        raise HTTPException(status_code=404)
    # The dependency's role rather than the query's `viewer_role`: that one is a
    # LEFT JOIN on `enrollment` and is NULL for a site administrator who is not
    # enrolled, which would hand them the student page and a submit form.
    can_edit = role in EDITOR_ROLES
    staff_view = can_edit and as_ != "student"
    return templates.TemplateResponse(
        request=request,
        name="challenge-staff.jinja" if staff_view else "challenge.jinja",
        context={
            "user": user,
            "course_id": course_id,
            "challenge": challenge,
            "title": challenge["title"],
            "can_edit": can_edit,
            # Staff looking at the student page got here on purpose, so offer
            # them the way back.
            "viewing_as_student": can_edit and not staff_view,
        },
    )


def check_solution_bytes(filename: str, contents: bytes) -> tuple[str, str] | str:
    """`(language, source)` for the bytes of a solution file, or the sentence
    that says why it was refused: the size, the extension and the UTF-8 chain.

    One rule with three callers - a student's submission, a teacher's reference
    and a pushed reference - so the browser and the CLI cannot disagree on what
    is accepted.
    """
    if len(contents) > MAX_UPLOAD_BYTES:
        return f"That file is {len(contents) / 1024:.0f} KB — the limit is 1 MB."

    extension = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    language = EXTENSION_TO_LANGUAGE.get(extension)
    if language is None:
        known = ", ".join(sorted("." + e for e in EXTENSION_TO_LANGUAGE))
        return f"Cannot tell the language of {filename!r}. Accepted: {known}."

    try:
        source = contents.decode("utf-8")
    except UnicodeDecodeError:
        return f"{filename} is not valid UTF-8 text."
    return language, source


async def read_solution_upload(solution: UploadFile) -> tuple[str, str, str] | str:
    """`(filename, language, source)` for an uploaded solution, or the sentence
    that says why it was refused.

    One rule with two callers - a student's submission and a teacher's reference
    solution - so the two cannot drift on what is accepted. The caller turns the
    sentence into its own alert.
    """
    filename = os.path.basename(solution.filename or "")
    if not filename:
        return "No file was uploaded."

    checked = check_solution_bytes(filename, await solution.read())
    if isinstance(checked, str):
        return checked
    language, source = checked
    return filename, language, source


@router.post("/courses/{course_id}/{challenge_id}/submissions")
async def post_submission(
    course_id: int,
    challenge_id: int,
    request: Request,
    db: DBDep,
    user: CurrentUser,
    role: ChallengeViewer,
    solution: Annotated[UploadFile, File()],
):
    """Enqueue an uploaded solution. The judge process picks it up from there.

    Behind the same gate as reading the challenge, so every submission on record
    is by someone who was enrolled when they made it.

    Errors are reported as a 200 with an error alert rather than a 4xx: htmx
    does not swap the response of an error status by default, and the fragment
    is the whole point of the request.
    """

    def alert(message: str, ok: bool = False):
        return templates.TemplateResponse(
            request=request,
            name="f-submit-result.jinja",
            context={"ok": ok, "message": message},
        )

    # One of the two places archiving is enforced, the other being
    # `post_course_enroll`. Before the upload is read, so an archived challenge
    # does not buffer a megabyte only to refuse it, and read through
    # `query_effective_archived_at` so that archiving the *course* closes this
    # too - the submit form is already gone from the page, and this is the
    # check behind it.
    if await query_effective_archived_at(db, challenge_id) is not None:
        return alert(
            "This challenge is archived. You can still read it and look back "
            "over your attempts, but it is not taking new submissions."
        )

    parsed = await read_solution_upload(solution)
    if isinstance(parsed, str):
        return alert(parsed)
    filename, language, source = parsed

    await insert_submission(
        db,
        user_id=user.id,
        challenge_id=challenge_id,
        language=language,
        filename=filename,
        source=source,
    )
    # get_db hands out a plain connection with no surrounding transaction
    await db.commit()

    return alert(
        f"{filename} was queued as a {language} submission. "
        "Results appear below as the judge works through it.",
        ok=True,
    )


def _own_delete_url_for(request: Request, course_id: int, challenge_id: int):
    """`_staff_delete_url_for`'s twin for the student's own history: row -> the
    URL `post_submission_delete_own` posts to. Written once so the poll and the
    delete's answer agree."""

    def url_for(submission) -> str:
        return str(
            request.url_for(
                "post_submission_delete_own",
                course_id=course_id,
                challenge_id=challenge_id,
                submission_id=submission["id"],
            )
        )

    return url_for


async def _own_rows(
    request: Request,
    db: DBDep,
    user,
    challenge_id: int,
    course_id: int | None = None,
    alert: dict | None = None,
):
    """The viewer's own rows. The Delete column is there only while the
    challenge is not archived (presentation: `_delete_attempt` decides). With
    `alert` (message, ok) the fragment also carries it, for the delete's
    answer; polls pass none. Without `course_id` it is read off the challenge."""
    submissions = await query_user_submissions(
        db, user_id=user.id, challenge_id=challenge_id
    )
    delete_url_for = None
    if await query_effective_archived_at(db, challenge_id) is None:
        if course_id is None:
            course_id = await query_challenge_course_id(db, challenge_id)
        if course_id is not None:
            delete_url_for = _own_delete_url_for(request, course_id, challenge_id)
    return templates.TemplateResponse(
        request=request,
        name="f-submissions.jinja",
        context={
            "submissions": submissions or [],
            "delete_url_for": delete_url_for,
            "alert": alert,
        },
    )


@router.get("/f/submissions/{challenge_id}")
async def get_fragment_submissions(
    challenge_id: int, request: Request, db: DBDep, user: CurrentUser,
    role: ChallengeMember,
):
    return await _own_rows(request, db, user, challenge_id)


@router.get("/f/leaderboard/{challenge_id}")
async def get_fragment_leaderboard(
    challenge_id: int, request: Request, db: DBDep, user: CurrentUser,
    role: ChallengeMember,
):
    ranking = await query_challenge_ranking(db, challenge_id)
    if ranking is None:
        raise HTTPException(status_code=404)
    score_threshold = await query_challenge_score_threshold(db, challenge_id)
    is_staff = role in EDITOR_ROLES
    entries = await query_challenge_leaderboard(
        db,
        challenge_id=challenge_id,
        ranking=ranking,
        include_hidden_references=is_staff,
    )
    return templates.TemplateResponse(
        request=request,
        name="f-leaderboard.jinja",
        context={
            "entries": entries or [],
            "ranking": ranking.value,
            "score_threshold": score_threshold,
            "user": user,
            "is_staff": is_staff,
        },
    )


@router.get("/challenges/{challenge_id}/samples/{testcase_id}/{kind}")
async def get_sample_file(
    challenge_id: int, testcase_id: int, kind: str, db: DBDep, user: CurrentUser,
    role: ChallengeMember,
):
    """Serve the input or expected output of a *public* test case.

    `query_sample_testcase` returns nothing for hidden test cases, so those
    404 rather than leaking the judge's data. The viewer must additionally be
    enrolled in the course - a sample belongs to the class it was set for, and
    an id is easy to guess - which is now `ChallengeMember`, the same gate as
    the challenge page the download link sits on.
    """
    if kind not in ("input", "output"):
        raise HTTPException(status_code=404)
    testcase = await query_sample_testcase(db, challenge_id, testcase_id)
    if testcase is None:
        raise HTTPException(status_code=404)

    relative = (
        testcase.input_path if kind == "input" else testcase.expected_output_path
    )
    if not core.storage.exists(relative):
        raise HTTPException(status_code=404)
    return _stored_file_download(
        relative, f"sample{testcase.execution_order + 1}_{kind}.txt"
    )


########################################################################
# One submission. Reached from the submission table on both the student's own
# challenge page and the staff view of a single student, which are the same
# fragment. Not nested under the course: the submission id already determines
# its challenge and course, so a course_id in the path would only be a segment
# to get wrong.


@router.get("/submissions/{submission_id}")
async def get_submission(
    submission_id: int, request: Request, db: DBDep, user: CurrentUser
):
    """A submission's source, its compiler output and its per-test outcomes."""
    submission = await query_submission(db, submission_id)
    if submission is None:
        raise HTTPException(status_code=404)
    is_staff = await authorize_submission(db, user, submission)
    is_reference = submission["reference_label"] is not None
    # A reference has no author to speak of: its `user_id` is the staff member
    # who added it, so nobody is "the author" and no per-student page exists.
    viewer_is_author = not is_reference and submission["user_id"] == user.id
    # Whether to draw the Delete button; the route decides for itself. The
    # archived read is only worth making for an author who is not staff.
    can_delete = not is_reference and (
        is_staff
        or (
            viewer_is_author
            and await query_effective_archived_at(db, submission["challenge_id"])
            is None
        )
    )

    course_id = submission["course_id"]
    challenge_id = submission["challenge_id"]
    if viewer_is_author or is_reference:
        back_url = request.url_for(
            "get_challenge", course_id=course_id, challenge_id=challenge_id
        )
        back_label = f"← Back to {submission['challenge_title']}"
    else:
        back_url = request.url_for(
            "get_challenge_student",
            course_id=course_id,
            challenge_id=challenge_id,
            student_id=submission["user_id"],
        )
        back_label = f"← Back to {submission['author_nickname']}'s attempts"

    outcomes = visible_outcomes(submission["outcomes"], is_staff)
    return templates.TemplateResponse(
        request=request,
        name="submission.jinja",
        context={
            "user": user,
            "submission": submission,
            **results_context(outcomes),
            "is_staff": is_staff,
            "viewer_is_author": viewer_is_author,
            "can_delete": can_delete,
            "is_reference": is_reference,
            "back_url": back_url,
            "back_label": back_label,
            "title": (
                f"{submission['reference_label']} · {submission['challenge_title']}"
                if is_reference
                else f"#{submission['attempt']} · {submission['challenge_title']}"
            ),
        },
    )


@router.post("/submissions/{submission_id}/delete")
async def post_submission_delete(
    submission_id: int, request: Request, db: DBDep, user: CurrentUser
):
    """Delete one attempt from its own page.

    Refused with 200 and an alert in `#submission-alert`; deleted, the page has
    nothing left to show, so the answer is an `HX-Redirect` to where the viewer
    came from: the challenge for the author, the student's page for staff.
    """
    submission = await query_submission(db, submission_id)
    if submission is None:
        raise HTTPException(status_code=404)
    message = await _delete_attempt(db, user, submission)
    if message is not None:
        return templates.TemplateResponse(
            request=request,
            name="f-edit-result.jinja",
            context={"message": message, "ok": False},
        )
    course_id = submission["course_id"]
    challenge_id = submission["challenge_id"]
    if submission["user_id"] != user.id and await _on_the_standings(
        db, submission["user_id"], challenge_id
    ):
        target = request.url_for(
            "get_challenge_student",
            course_id=course_id,
            challenge_id=challenge_id,
            student_id=submission["user_id"],
        )
    else:
        target = request.url_for(
            "get_challenge", course_id=course_id, challenge_id=challenge_id
        )
    return Response(status_code=204, headers={"HX-Redirect": str(target)})


@router.get("/f/submission/{submission_id}")
async def get_fragment_submission_results(
    submission_id: int, request: Request, db: DBDep, user: CurrentUser
):
    """The results half of the submission page, polled while it is still being
    judged. Deliberately a different query from the page's: the source never
    changes and there is no point shipping it every two seconds."""
    submission = await query_submission_outcomes(db, submission_id)
    if submission is None:
        raise HTTPException(status_code=404)
    is_staff = await authorize_submission(db, user, submission)
    outcomes = visible_outcomes(submission["outcomes"], is_staff)
    return templates.TemplateResponse(
        request=request,
        name="f-submission-results.jinja",
        context={
            "submission": submission,
            **results_context(outcomes),
            "is_staff": is_staff,
        },
    )


########################################################################
# The staff view of a challenge. Like the editor below, every route here
# depends on ChallengeEditor - these pages show one student's work to another
# person, so the check is access control and not just an affordance.


@router.get("/f/standings/{challenge_id}")
async def get_fragment_standings(
    challenge_id: int,
    course_id: int,
    request: Request,
    db: DBDep,
    role: ChallengeEditor,
):
    standings = await query_challenge_standings(db, challenge_id=challenge_id)
    return templates.TemplateResponse(
        request=request,
        name="f-standings.jinja",
        context={
            "standings": standings or [],
            "course_id": course_id,
            "challenge_id": challenge_id,
        },
    )


def _staff_delete_url_for(
    request: Request, course_id: int, challenge_id: int, student_id: int
):
    """What `f-submissions.jinja` calls to put a Delete button on a row of the
    staff page: row -> the URL it posts to. Written once because the poll and
    the delete's own answer must agree, or the buttons vanish on the first poll."""

    def url_for(submission) -> str:
        return str(
            request.url_for(
                "post_student_submission_delete",
                course_id=course_id,
                challenge_id=challenge_id,
                student_id=student_id,
                submission_id=submission["id"],
            )
        )

    return url_for


async def _student_rows(
    request: Request,
    db: DBDep,
    course_id: int,
    challenge_id: int,
    student_id: int,
    alert: dict | None = None,
):
    """The staff page's rows for one student. With `alert` (message, ok) the
    fragment also carries it out of band, for the delete's answer; polls pass
    none and so never touch the alert."""
    submissions = await query_user_submissions(
        db, user_id=student_id, challenge_id=challenge_id
    )
    return templates.TemplateResponse(
        request=request,
        name="f-submissions.jinja",
        context={
            "submissions": submissions or [],
            "empty_message": "This student has not submitted anything yet.",
            "delete_url_for": _staff_delete_url_for(
                request, course_id, challenge_id, student_id
            ),
            "alert": alert,
        },
    )


@router.get("/f/students/{course_id}/{challenge_id}/{student_id}")
async def get_fragment_student_submissions(
    course_id: int,
    challenge_id: int,
    student_id: int,
    request: Request,
    db: DBDep,
    role: ChallengeEditor,
):
    """One student's attempts, for the staff page. Same query and same fragment
    as the student's own history - only the user id differs.

    The course is in the path because the authorization the fragment inherits
    is the course's, not the challenge's.
    """
    return await _student_rows(request, db, course_id, challenge_id, student_id)


async def _delete_attempt(db: DBDep, user, submission) -> str | None:
    """Delete `submission` for `user`. None on success, else the alert text.

    Commits. The caller has already 404'd a missing row and checked any path
    ids against it. Authorization is `authorize_submission_delete`'s; archiving
    is asked here, because for a student it is an alert rather than a refusal.
    """
    is_staff = await authorize_submission_delete(db, user, submission)
    if not is_staff and (
        await query_effective_archived_at(db, submission["challenge_id"]) is not None
    ):
        return "This challenge is archived. Your attempts are kept as they are."
    if not await delete_student_submission(db, submission["id"]):
        return (
            "A judge is running this attempt right now. Nothing was deleted — "
            "try again in a moment."
        )
    # get_db hands out a plain connection with no surrounding transaction
    await db.commit()
    # With a hard delete this line is the only trace of the attempt.
    logger.info(
        "attempt %s deleted by user %s",
        submission["id"],
        user.id,
        extra={
            "actor_id": user.id,
            "by_author": submission["user_id"] == user.id,
            "course_id": submission["course_id"],
            "challenge_id": submission["challenge_id"],
            "author_id": submission["user_id"],
            "submission_id": submission["id"],
            "attempt": submission["attempt"],
            "attempt_filename": submission["filename"],  # `filename` is a LogRecord attribute
            "status": submission["status"],
            "score": submission["score"],
        },
    )
    return None


@router.post(
    "/courses/{course_id}/{challenge_id}/students/{student_id}"
    "/submissions/{submission_id}/delete"
)
async def post_student_submission_delete(
    course_id: int,
    challenge_id: int,
    student_id: int,
    submission_id: int,
    request: Request,
    db: DBDep,
    user: CurrentUser,
    role: ChallengeEditor,
):
    """Delete one attempt from the staff page of a student.

    The row must belong to the challenge and the student in the path: the
    editor gate vouches for the course and the challenge, nothing else, and
    without this check staff of one course could name their own and delete
    another's attempts. Answers with the rows, and the alert out of band.
    """
    submission = await query_submission(db, submission_id)
    if (
        submission is None
        or submission["challenge_id"] != challenge_id
        or submission["user_id"] != student_id
    ):
        raise HTTPException(status_code=404)
    message = await _delete_attempt(db, user, submission)
    alert = (
        {"message": "Attempt deleted.", "ok": True}
        if message is None
        else {"message": message, "ok": False}
    )
    return await _student_rows(
        request, db, course_id, challenge_id, student_id, alert=alert
    )


@router.post("/courses/{course_id}/{challenge_id}/submissions/{submission_id}/delete")
async def post_submission_delete_own(
    course_id: int,
    challenge_id: int,
    submission_id: int,
    request: Request,
    db: DBDep,
    user: CurrentUser,
    role: ChallengeViewer,
):
    """Delete one attempt from the challenge page's own history.

    Behind the same gate as `post_submission`. The row must belong to the
    challenge in the path; `_delete_attempt` then refuses anyone who is neither
    its author nor staff. Answers with the viewer's own rows and the alert.
    """
    submission = await query_submission(db, submission_id)
    if submission is None or submission["challenge_id"] != challenge_id:
        raise HTTPException(status_code=404)
    message = await _delete_attempt(db, user, submission)
    alert = (
        {"message": "Attempt deleted.", "ok": True}
        if message is None
        else {"message": message, "ok": False}
    )
    return await _own_rows(
        request, db, user, challenge_id, course_id=course_id, alert=alert
    )


async def _on_the_standings(db: DBDep, student_id: int, challenge_id: int) -> bool:
    """Whether `get_challenge_student` has a page for this person.

    Only people the standings would list: someone who has submitted, or a
    student enrolled on the course. Anyone else is a stranger to this
    challenge and their name is none of this page's business. Also what the
    delete from the submission page asks, to know where it may send staff.
    """
    enrolled = await query_user_role(db, user_id=student_id, challenge_id=challenge_id)
    submissions = await query_user_submissions(
        db, user_id=student_id, challenge_id=challenge_id
    )
    return enrolled is not None or submissions is not None


@router.get("/courses/{course_id}/{challenge_id}/students/{student_id}")
async def get_challenge_student(
    course_id: int,
    challenge_id: int,
    student_id: int,
    request: Request,
    db: DBDep,
    user: CurrentUser,
    role: ChallengeEditor,
):
    """Everything one student has handed in for one challenge."""
    challenge = await query_challenge(db, user_id=user.id, challenge_id=challenge_id)
    if challenge is None:
        raise HTTPException(status_code=404)
    student = await query_user(db, student_id)
    if student is None:
        raise HTTPException(status_code=404)

    if not await _on_the_standings(db, student_id, challenge_id):
        raise HTTPException(status_code=404)

    return templates.TemplateResponse(
        request=request,
        name="challenge-student.jinja",
        context={
            "user": user,
            "course_id": course_id,
            "challenge": challenge,
            "student": student,
            "title": f"{student.nickname} · {challenge['title']}",
        },
    )


@router.post("/courses/{course_id}/{challenge_id}/regrade")
async def post_regrade(
    course_id: int,
    challenge_id: int,
    request: Request,
    db: DBDep,
    role: ChallengeEditor,
):
    """Discard every outcome of this challenge and requeue every submission.

    Refused while a judge is mid-run: that run would insert the outcomes of the
    old grading after the reset and mark its submission done, leaving exactly
    one stale score with nothing to mark it as stale. The window is a few
    seconds, so asking staff to press the button again is enough.
    """

    def alert(message: str, ok: bool = False):
        return templates.TemplateResponse(
            request=request,
            name="f-edit-result.jinja",
            context={"ok": ok, "message": message},
        )

    running = await count_running_submissions(db, challenge_id)
    if running:
        return alert(
            f"A judge is running {running} submission"
            f"{'' if running == 1 else 's'} of this challenge right now. "
            "Nothing was changed — try again in a moment."
        )

    requeued = await regrade_challenge(db, challenge_id)
    # get_db hands out a plain connection with no surrounding transaction
    await db.commit()

    if not requeued:
        return alert("There is nothing to regrade: nobody has submitted yet.", ok=True)
    return alert(
        f"{requeued} submission{'' if requeued == 1 else 's'} requeued on the "
        "active test cases. Scores reappear in the table below as the judge "
        "works through the queue.",
        ok=True,
    )
