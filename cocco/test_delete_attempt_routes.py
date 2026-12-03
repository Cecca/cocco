"""Deleting an attempt: who may, and what each route and fragment does."""

import logging

import pytest
from fastapi import HTTPException
from sqlalchemy import func, insert, select, update

from cocco.conftest import PUBLISHED
from cocco import schema
from cocco.model import (
    Administrator,
    Challenge,
    Course,
    Enrollment,
    OutcomeEnum,
    ReferenceVisibility,
    Submission,
    SubmissionStatus,
    TestCase,
    TestOutcome,
    User,
    UserRole,
)
from cocco.repository.challenges import (
    query_challenge_leaderboard,
    query_challenge_standings,
)
from cocco.web.access import Forbidden, authorize_submission_delete

TEACHER = "alice@unipd.it"
STUDENT = "bob@unipd.it"
OTHER_STUDENT = "dave@unipd.it"
OTHER_TEACHER = "charlie@unipd.it"
COLLABORATOR = "erin@unipd.it"
ADMIN = "root@unipd.it"
LEFT = "frank@unipd.it"

WHO = {
    "alice": TEACHER, "bob": STUDENT, "dave": OTHER_STUDENT,
    "charlie": OTHER_TEACHER, "erin": COLLABORATOR, "root": ADMIN, "frank": LEFT,
}


@pytest.fixture
async def world(app_engine):
    ids: dict = {}
    async with app_engine.connect() as conn:
        for nickname, email in WHO.items():
            ids[nickname] = (
                await conn.execute(
                    insert(User)
                    .values(email=email, nickname=nickname, image=b"",
                            image_mime="image/svg+xml")
                    .returning(User.c.id)
                )
            ).scalar_one()
        await conn.execute(insert(Administrator).values(email=ADMIN))
        for name in ("course", "other"):
            ids[name] = (
                await conn.execute(
                    insert(Course).values(title=name, description="...")
                    .returning(Course.c.id)
                )
            ).scalar_one()
        for who, course, role in (
            ("alice", "course", UserRole.teacher),
            ("erin", "course", UserRole.collaborator),
            ("bob", "course", UserRole.student),
            ("dave", "course", UserRole.student),
            ("charlie", "other", UserRole.teacher),
        ):
            await conn.execute(
                insert(Enrollment).values(
                    user_id=ids[who], course_id=ids[course], role=role
                )
            )
        for name, course in (("challenge", "course"), ("elsewhere", "other")):
            ids[name] = (
                await conn.execute(
                    insert(Challenge)
                    .values(title=name, description="...", course_id=ids[course],
                            max_memory_bytes=1 << 20, max_time_s=1.0,
                            max_threads=1, visible_from=PUBLISHED)
                    .returning(Challenge.c.id)
                )
            ).scalar_one()
        ids["tc"] = (
            await conn.execute(
                insert(TestCase)
                .values(challenge_id=ids["challenge"], execution_order=1,
                        input_path="in", expected_output_path="out")
                .returning(TestCase.c.id)
            )
        ).scalar_one()
        await conn.commit()
    return ids


async def _submit(app_engine, world, who="bob", filename="a.py", score=None,
                  status=SubmissionStatus.done, challenge="challenge", **extra):
    async with app_engine.connect() as conn:
        sid = (
            await conn.execute(
                insert(Submission)
                .values(user_id=world[who], challenge_id=world[challenge],
                        language="python", filename=filename, source="1",
                        status=status, **extra)
                .returning(Submission.c.id)
            )
        ).scalar_one()
        if score is not None:
            await conn.execute(
                insert(TestOutcome).values(
                    submission_id=sid, testcase_id=world["tc"],
                    outcome=OutcomeEnum.success, elapsed_s=0.1, score=score,
                )
            )
        await conn.commit()
    return sid


async def _exists(app_engine, sid) -> bool:
    async with app_engine.connect() as conn:
        return (
            await conn.execute(select(Submission.c.id).where(Submission.c.id == sid))
        ).first() is not None


async def _user(app_engine, nickname_id) -> schema.User:
    from cocco.repository.users import query_user

    async with app_engine.connect() as conn:
        return schema.User.model_validate(await query_user(conn, nickname_id))


def _staff_url(world, sid, student="bob", course="course", challenge="challenge"):
    return (
        f"/courses/{world[course]}/{world[challenge]}/students/{world[student]}"
        f"/submissions/{sid}/delete"
    )


# ----- authorize_submission_delete -------------------------------------------


async def _verdict(app_engine, world, viewer, sid):
    from cocco.repository.challenges import query_submission

    user = await _user(app_engine, world[viewer])
    async with app_engine.connect() as conn:
        submission = await query_submission(conn, sid)
        return await authorize_submission_delete(conn, user, submission)


@pytest.mark.parametrize("viewer", ["alice", "erin", "root"])
async def test_staff_may_delete_any_attempt(app_engine, world, viewer):
    sid = await _submit(app_engine, world)
    assert await _verdict(app_engine, world, viewer, sid) is True


async def test_the_author_may_delete_but_is_not_staff(app_engine, world):
    sid = await _submit(app_engine, world)
    assert await _verdict(app_engine, world, "bob", sid) is False


@pytest.mark.parametrize("viewer", ["dave", "charlie"])
async def test_anyone_else_is_forbidden(app_engine, world, viewer):
    sid = await _submit(app_engine, world)
    with pytest.raises(Forbidden):
        await _verdict(app_engine, world, viewer, sid)


async def test_an_author_who_left_the_course_is_forbidden(app_engine, world):
    sid = await _submit(app_engine, world, who="frank")
    with pytest.raises(Forbidden):
        await _verdict(app_engine, world, "frank", sid)


async def test_an_author_on_a_hidden_challenge_is_refused_like_reading(
    app_engine, world
):
    sid = await _submit(app_engine, world)
    async with app_engine.connect() as conn:
        await conn.execute(
            update(Challenge).where(Challenge.c.id == world["challenge"])
            .values(visible_from=None)
        )
        await conn.commit()
    with pytest.raises(HTTPException) as refused:
        await _verdict(app_engine, world, "bob", sid)
    assert refused.value.status_code == 404
    # staff still pass
    assert await _verdict(app_engine, world, "alice", sid) is True


@pytest.mark.parametrize("viewer", ["alice", "bob"])
async def test_a_reference_is_a_404_even_for_staff(app_engine, world, viewer):
    ref = await _submit(
        app_engine, world, who="alice", filename="ref.py",
        reference_label="Naive", reference_visibility=ReferenceVisibility.hidden,
    )
    with pytest.raises(HTTPException) as refused:
        await _verdict(app_engine, world, viewer, ref)
    assert refused.value.status_code == 404


# ----- route (a): the staff page of one student ------------------------------


async def test_a_teacher_deletes_from_the_student_page(
    make_client, world, app_engine
):
    first = await _submit(app_engine, world, filename="first.py", score=1)
    second = await _submit(app_engine, world, filename="second.py", score=2)
    client = make_client(as_=TEACHER)
    response = client.post(_staff_url(world, first))
    assert response.status_code == 200
    assert "first.py" not in response.text and "second.py" in response.text
    # a <div> before the rows would make htmx's <template> parse drop them
    assert '<hx-partial hx-target="#attempts-alert"' in response.text
    assert "hx-swap-oob" not in response.text
    assert response.text.lstrip().startswith(("<hx-partial", "<tr"))
    assert "alert-success" in response.text
    # the surviving row still has its button, pointing at route (a)
    assert _staff_url(world, second) in response.text
    assert not await _exists(app_engine, first)
    assert await _exists(app_engine, second)


@pytest.mark.parametrize("who", [COLLABORATOR, ADMIN])
async def test_other_staff_delete_too(make_client, world, app_engine, who):
    sid = await _submit(app_engine, world)
    assert make_client(as_=who).post(_staff_url(world, sid)).status_code == 200
    assert not await _exists(app_engine, sid)


async def test_staff_of_another_course_get_a_404(make_client, world, app_engine):
    # their own course in the path, somebody else's submission id
    sid = await _submit(app_engine, world)
    other = await _submit(app_engine, world, challenge="elsewhere")
    client = make_client(as_=OTHER_TEACHER)
    url = (
        f"/courses/{world['other']}/{world['elsewhere']}/students/{world['bob']}"
        f"/submissions/{sid}/delete"
    )
    assert client.post(url).status_code == 404
    assert await _exists(app_engine, sid)
    # and a genuine one of theirs works
    url = (
        f"/courses/{world['other']}/{world['elsewhere']}/students/{world['bob']}"
        f"/submissions/{other}/delete"
    )
    assert client.post(url).status_code == 200


async def test_a_path_that_does_not_match_the_row_is_a_404(
    make_client, world, app_engine
):
    sid = await _submit(app_engine, world)
    client = make_client(as_=TEACHER)
    assert client.post(_staff_url(world, sid, student="dave")).status_code == 404
    assert client.post(_staff_url(world, 99999)).status_code == 404
    other = await _submit(app_engine, world, challenge="elsewhere")
    assert client.post(_staff_url(world, other)).status_code == 404
    assert await _exists(app_engine, sid) and await _exists(app_engine, other)


async def test_a_student_cannot_use_the_staff_route(make_client, world, app_engine):
    sid = await _submit(app_engine, world)
    response = make_client(as_=STUDENT).post(_staff_url(world, sid))
    assert response.status_code == 403
    assert await _exists(app_engine, sid)


async def test_a_reference_cannot_be_deleted_here(make_client, world, app_engine):
    ref = await _submit(
        app_engine, world, who="alice", filename="ref.py",
        reference_label="Naive", reference_visibility=ReferenceVisibility.hidden,
    )
    url = _staff_url(world, ref, student="alice")
    assert make_client(as_=TEACHER).post(url).status_code == 404
    assert await _exists(app_engine, ref)


def _own_url(world, sid, course="course", challenge="challenge"):
    return f"/courses/{world[course]}/{world[challenge]}/submissions/{sid}/delete"


def _routes(world, sid):
    """Every route that deletes an attempt, with who posts to it."""
    return {
        "page": (f"/submissions/{sid}/delete", STUDENT),
        "staff": (_staff_url(world, sid), TEACHER),
        "own": (_own_url(world, sid), STUDENT),
    }


@pytest.mark.parametrize("route", ["staff", "own", "page"])
async def test_delete_refuses_while_running(make_client, world, app_engine, route):
    sid = await _submit(app_engine, world, status=SubmissionStatus.running)
    url, who = _routes(world, sid)[route]
    response = make_client(as_=who).post(url)
    assert response.status_code == 200
    assert "alert-error" in response.text and "judge is running" in response.text
    assert await _exists(app_engine, sid)


async def test_a_queued_attempt_can_be_deleted(make_client, world, app_engine):
    sid = await _submit(app_engine, world, status=SubmissionStatus.queued)
    assert make_client(as_=TEACHER).post(_staff_url(world, sid)).status_code == 200
    assert not await _exists(app_engine, sid)


# ----- route (b): the student's own history ----------------------------------


async def _archive(app_engine, world, what):
    async with app_engine.connect() as conn:
        table, key = (Challenge, "challenge") if what == "challenge" else (Course, "course")
        await conn.execute(
            update(table).where(table.c.id == world[key]).values(archived_at=func.now())
        )
        await conn.commit()


async def test_the_author_deletes_from_their_own_history(
    make_client, world, app_engine
):
    first = await _submit(app_engine, world, filename="first.py", score=1)
    second = await _submit(app_engine, world, filename="second.py", score=2)
    response = make_client(as_=STUDENT).post(_own_url(world, first))
    assert response.status_code == 200
    assert "first.py" not in response.text and "second.py" in response.text
    assert '<hx-partial hx-target="#attempts-alert"' in response.text
    assert "alert-success" in response.text
    assert _own_url(world, second) in response.text
    assert "/students/" not in response.text
    assert not await _exists(app_engine, first)
    assert await _exists(app_engine, second)


async def test_another_students_attempt_is_refused(make_client, world, app_engine):
    sid = await _submit(app_engine, world, who="bob")
    response = make_client(as_="dave@unipd.it").post(_own_url(world, sid))
    assert response.status_code == 403
    assert await _exists(app_engine, sid)


@pytest.mark.parametrize("what", ["challenge", "course"])
async def test_an_archived_challenge_keeps_the_attempt(
    make_client, world, app_engine, what
):
    sid = await _submit(app_engine, world)
    await _archive(app_engine, world, what)
    response = make_client(as_=STUDENT).post(_own_url(world, sid))
    assert response.status_code == 200
    assert "alert-error" in response.text and "archived" in response.text
    assert "/delete" not in response.text.replace("#attempts-alert", "")
    assert await _exists(app_engine, sid)


async def test_a_non_member_cannot_delete_from_the_history(
    make_client, world, app_engine
):
    sid = await _submit(app_engine, world)
    assert make_client(as_=OTHER_TEACHER).post(_own_url(world, sid)).status_code == 403
    assert await _exists(app_engine, sid)


async def test_a_blocked_author_is_refused(make_client, world, app_engine):
    sid = await _submit(app_engine, world)
    client = make_client(as_=STUDENT)  # signed in before the block
    async with app_engine.connect() as conn:
        await conn.execute(
            update(User).where(User.c.id == world["bob"]).values(blocked_at=func.now())
        )
        await conn.commit()
    response = client.post(_own_url(world, sid))
    assert response.status_code == 403
    assert await _exists(app_engine, sid)


async def test_a_challenge_mismatch_is_a_404_on_the_history_route(
    make_client, world, app_engine
):
    other = await _submit(app_engine, world, challenge="elsewhere")
    sid = await _submit(app_engine, world)
    client = make_client(as_=STUDENT)
    assert client.post(_own_url(world, other)).status_code == 404
    assert client.post(_own_url(world, 99999)).status_code == 404
    assert await _exists(app_engine, other) and await _exists(app_engine, sid)
    assert client.post(_own_url(world, sid)).status_code == 200


@pytest.mark.parametrize("what", ["challenge", "course"])
async def test_the_student_fragment_has_no_delete_once_archived(
    make_client, world, app_engine, what
):
    await _submit(app_engine, world)
    await _archive(app_engine, world, what)
    student = make_client(as_=STUDENT).get(f"/f/submissions/{world['challenge']}")
    assert student.status_code == 200
    assert "/delete" not in student.text and "Delete" not in student.text


async def test_the_challenge_page_has_the_alert_slot_and_column(
    make_client, world, app_engine
):
    url = f"/courses/{world['course']}/{world['challenge']}"
    page = make_client(as_=STUDENT).get(url)
    assert 'id="attempts-alert"' in page.text
    assert '<th class="w-20"></th>' in page.text
    await _archive(app_engine, world, "challenge")
    page = make_client(as_=STUDENT).get(url)
    assert 'id="attempts-alert"' in page.text
    assert '<th class="w-20"></th>' not in page.text


# ----- rendering -------------------------------------------------------------


async def test_the_staff_poll_and_the_student_fragment(
    make_client, world, app_engine
):
    sid = await _submit(app_engine, world, score=1)
    running = await _submit(app_engine, world, status=SubmissionStatus.running)
    poll = make_client(as_=TEACHER).get(
        f"/f/students/{world['course']}/{world['challenge']}/{world['bob']}"
    )
    assert poll.status_code == 200
    assert _staff_url(world, sid) in poll.text
    assert _staff_url(world, running) in poll.text

    def form(sid):
        start = poll.text.index(_staff_url(world, sid))
        return poll.text[start:poll.text.index("</form>", start)]

    assert "disabled" in form(running) and "disabled" not in form(sid)
    # a poll never carries the alert
    assert "attempts-alert" not in poll.text

    page = make_client(as_=TEACHER).get(
        f"/courses/{world['course']}/{world['challenge']}/students/{world['bob']}"
    )
    assert 'id="attempts-alert"' in page.text

    student = make_client(as_=STUDENT).get(f"/f/submissions/{world['challenge']}")
    assert student.status_code == 200
    # the student's rows carry route (b)'s URL, never the staff one
    assert _own_url(world, sid) in student.text
    assert "/students/" not in student.text


# ----- effects ---------------------------------------------------------------


async def test_deleting_the_best_attempt_promotes_the_next(
    make_client, world, app_engine
):
    low = await _submit(app_engine, world, filename="low.py", score=1)
    best = await _submit(app_engine, world, filename="best.py", score=5)
    client = make_client(as_=TEACHER)

    async with app_engine.connect() as conn:
        [row] = [r for r in await query_challenge_standings(conn, world["challenge"])
                 if r["user_id"] == world["bob"]]
        assert row["best_submission_id"] == best
    assert client.post(_staff_url(world, best)).status_code == 200
    async with app_engine.connect() as conn:
        [row] = [r for r in await query_challenge_standings(conn, world["challenge"])
                 if r["user_id"] == world["bob"]]
        assert row["best_submission_id"] == low and row["n_attempts"] == 1
        board = await query_challenge_leaderboard(conn, world["challenge"])
    assert [e["user_id"] for e in board if e["user_id"] is not None] == [world["bob"]]

    assert client.post(_staff_url(world, low)).status_code == 200
    async with app_engine.connect() as conn:
        board = await query_challenge_leaderboard(conn, world["challenge"])
    assert not [e for e in (board or []) if e["user_id"] is not None]


async def test_a_delete_is_logged(make_client, world, app_engine, caplog):
    sid = await _submit(app_engine, world, filename="gone.py", score=3)
    client = make_client(as_=TEACHER)
    with caplog.at_level(logging.INFO, logger="cocco.web.challenges"):
        assert client.post(_staff_url(world, sid)).status_code == 200
    [record] = [r for r in caplog.records if r.name == "cocco.web.challenges"]
    assert record.actor_id == world["alice"] and record.by_author is False
    assert record.author_id == world["bob"] and record.submission_id == sid
    assert record.course_id == world["course"]
    assert record.challenge_id == world["challenge"]
    assert record.attempt_filename == "gone.py" and record.attempt == 1


# ----- route (c): the submission page ----------------------------------------


def _page_url(sid):
    return f"/submissions/{sid}/delete"


def _has_delete(html, sid) -> bool:
    # url_for renders an absolute URL under the test client's host
    return f'hx-post="http://testserver{_page_url(sid)}"' in html


def _challenge_url(world):
    return f"/courses/{world['course']}/{world['challenge']}"


async def test_the_author_deletes_from_the_page(make_client, world, app_engine):
    sid = await _submit(app_engine, world)
    response = make_client(as_=STUDENT).post(_page_url(sid))
    assert response.status_code == 204
    assert response.headers["HX-Redirect"].endswith(_challenge_url(world))
    assert not await _exists(app_engine, sid)


async def test_staff_are_sent_to_the_students_page(make_client, world, app_engine):
    sid = await _submit(app_engine, world)
    response = make_client(as_=TEACHER).post(_page_url(sid))
    assert response.status_code == 204
    assert response.headers["HX-Redirect"].endswith(
        f"{_challenge_url(world)}/students/{world['bob']}"
    )
    assert not await _exists(app_engine, sid)


async def test_staff_are_sent_to_the_standings_when_the_page_would_404(
    make_client, world, app_engine
):
    sid = await _submit(app_engine, world, who="frank")
    response = make_client(as_=TEACHER).post(_page_url(sid))
    assert response.status_code == 204
    assert response.headers["HX-Redirect"].endswith(_challenge_url(world))
    assert not await _exists(app_engine, sid)


async def test_another_student_cannot_delete_from_the_page(
    make_client, world, app_engine
):
    sid = await _submit(app_engine, world)
    assert make_client(as_=OTHER_STUDENT).post(_page_url(sid)).status_code == 403
    assert await _exists(app_engine, sid)


@pytest.mark.parametrize("who", [TEACHER, STUDENT])
async def test_a_reference_or_missing_id_is_a_404_on_the_page(
    make_client, world, app_engine, who
):
    ref = await _submit(
        app_engine, world, who="alice", filename="ref.py",
        reference_label="Naive", reference_visibility=ReferenceVisibility.source,
    )
    client = make_client(as_=who)
    assert client.post(_page_url(ref)).status_code == 404
    assert client.post(_page_url(ref + 1000)).status_code == 404
    assert await _exists(app_engine, ref)


async def test_an_archived_challenge_on_the_page(make_client, world, app_engine):
    sid = await _submit(app_engine, world)
    await _archive(app_engine, world, "challenge")
    response = make_client(as_=STUDENT).post(_page_url(sid))
    assert response.status_code == 200
    assert "alert-error" in response.text and "archived" in response.text
    assert await _exists(app_engine, sid)
    response = make_client(as_=TEACHER).post(_page_url(sid))
    assert response.status_code == 204
    assert not await _exists(app_engine, sid)


async def test_the_page_shows_delete_to_author_and_staff(
    make_client, world, app_engine
):
    sid = await _submit(app_engine, world)
    for who in (STUDENT, TEACHER):
        page = make_client(as_=who).get(f"/submissions/{sid}")
        assert page.status_code == 200
        assert _has_delete(page.text, sid)
        assert 'id="submission-alert"' in page.text


async def test_the_page_hides_delete_where_it_would_be_refused(
    make_client, world, app_engine
):
    ref = await _submit(
        app_engine, world, who="alice", filename="ref.py",
        reference_label="Naive", reference_visibility=ReferenceVisibility.source,
    )
    for who in (TEACHER, STUDENT):
        page = make_client(as_=who).get(f"/submissions/{ref}")
        assert page.status_code == 200
        assert not _has_delete(page.text, ref)
    sid = await _submit(app_engine, world)
    await _archive(app_engine, world, "challenge")
    page = make_client(as_=STUDENT).get(f"/submissions/{sid}")
    assert page.status_code == 200
    assert not _has_delete(page.text, sid)
    assert 'id="submission-alert"' in page.text
