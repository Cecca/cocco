---
status: done
---

# Delete an attempt

## The problem

There is no way to remove an attempt. A wrong file, a test upload, or a submission made by mistake
stays in a student's history for good. If it is their best attempt, it also sets their standings and
leaderboard entry. The only ways out today are deleting the whole challenge or editing the database
by hand.

Add a **Delete** button in three places:

1. **Staff view of one student**: each attempt row of
   `/courses/{course_id}/{challenge_id}/students/{student_id}` (`get_challenge_student`,
   `challenge-student.jinja`).
2. **Student's own history**: each attempt row on the challenge page (`challenge.jinja`, rows from
   `get_fragment_submissions`). A student deletes only their own attempts.
3. **Submission page** `/submissions/{id}` (`get_submission`, `submission.jinja`): for the author and
   for course staff.

All three remove the submission and its outcomes. The pages, standings and leaderboard then look as
if the attempt had never been made.

## Decisions

1. **Who may delete: one rule, spelled once.**
   - **Staff** (`EDITOR_ROLES`, administrators included via `effective_challenge_role`): any
     student's attempt on their course's challenges.
   - **The author**: their own attempt, while they are on the course and the challenge is visible to
     them (`require_challenge_visible`) and **not archived** (see 4).
   - **Nobody else**, and **never a reference** here. References keep their own Delete on the editor
     card, so this path answers 404 for them, the same answer as a missing id.

   This rule is `authorize_submission`'s, narrowed for writing. It lives beside it in
   `cocco/web/access.py` as `authorize_submission_delete`, so the three routes can't drift apart.
   Blocked accounts are already refused by `CurrentUser`.
2. **A hard delete (confirm).** The `submission` row and its `testoutcome` rows go. Nothing is kept
   and there is no "deleted" flag. This matches `delete_reference` and the challenge cascade, and
   avoids adding a column that every reader of `submission` would then have to filter. Since
   students can now delete, a soft delete would let staff see what was removed. I'd still go hard
   and rely on the log line (step 4) as the trace, but this is the decision most worth a second look
   now that students are in.
3. **Attempt numbers close up (confirm).** `attempt` is `row_number() OVER (ORDER BY enqueued)` in
   `query_user_submissions`, not a stored number. Deleting #2 of #1–#4 turns #3 and #4 into #2 and
   #3, and the submission page's "Attempt #N" heading follows. Keeping gaps would need a stored
   column and a migration. The confirmation text warns about the renumbering.
4. **Archived: staff yes, students no.** An archived challenge is "read-only for the people already
   on it", and deleting is a write. Staff keep editing an archived challenge, so they can delete.
   This is a **fourth archiving enforcement point**, next to `post_submission`, `post_course_enroll`
   and the exercise Run/Check routes. `pages.md` says "exactly three", so update it. The check reads
   `query_effective_archived_at` (challenge *or* course), like `post_submission`. The student's
   button is hidden on an archived challenge too, but that is presentation only.
5. **Refused while running, allowed while queued.** Same rule as `delete_reference`, for the reason
   `lock_challenge_submissions` gives: deleting a row the judge is running would make
   `insert_test_outcomes` violate a foreign key and crash the judge process. A queued row is safe
   once locked `FOR UPDATE`, because `pull_queued_submission` uses `skip_locked=True`. A student
   deleting a queued attempt also frees a judge slot, which is fine.
6. **Confirm with `hx-confirm`, not a `<dialog>`.** This follows `f-challenge-references.jinja`'s
   per-row Delete. The history `tbody` is re-polled every 2s and would rebuild N dialogs, and the
   browser's `confirm()` holds up the poll. The submission page has only one button, but it uses
   `hx-confirm` too so the three read alike.

## Steps

### 1. Repository: `delete_student_submission` (`cocco/repository/lifecycle.py`)

Every hand-written deletion lives in `lifecycle`, so this goes there, next to `delete_reference`.
Factor out the shared part instead of copying it:

```python
async def _delete_submission_unless_running(conn, submission_id, *where) -> bool:
    """Lock the submission FOR UPDATE (filtered by `where` too), refuse (False)
    when there is none or a judge is running it, else delete its outcomes and
    then it. Locks `submission` before touching `testoutcome`, the judge's order."""
```

- `delete_reference(conn, submission_id)` becomes a call with
  `Submission.c.reference_label.is_not(None)`. Its behaviour and its tests don't change.
- `delete_student_submission(conn, submission_id) -> bool` passes `_is_student_submission()` (from
  `rules`, if its shape fits a `where`; otherwise `reference_label.is_(None)`).
- Ownership (which challenge, which author) is **not** checked here. The web layer has already
  loaded the row and authorized it (step 3), the way `post_reference_delete` calls `_the_reference`
  first. The repository's predicate is the backstop that keeps a reference from ever going this way.
- Neither function commits. There are **no files** to unlink: `submission.source` is a column, and
  `Storage` isn't involved.

A `False` here, after the web layer has found the row, means "running" in practice. A row deleted by
somebody else in between also returns `False`. The alert says "Nothing was deleted — try again in a
moment", which is right for both cases.

Update `delete_challenge`'s docstring: "This is the one place in the application that destroys a
submission" is no longer true. Name the other places (`delete_reference`,
`delete_student_submission`) and say where the line now sits: a single attempt can be removed by its
author or by staff, but blocking someone or removing their enrollment still never retracts their
work.

### 2. Reading the row

The routes need `id, user_id, challenge_id, course_id, reference_label, reference_visibility,
status, attempt, filename`. `query_submission` already returns most of these: `submission.jinja`
reads `course_id`, `challenge_id`, `attempt`, `reference_label`, and `authorize_submission` reads
`user_id`. Reuse it. It also carries `source`, which costs nothing on a one-off read. Add any missing
column (likely `status`) to it rather than writing a second query.

### 3. Authorization (`cocco/web/access.py`)

```python
async def authorize_submission_delete(db, user, submission) -> bool:
    """Let the viewer delete this submission, or raise. Returns True for staff.

    404 for a reference (the editor card owns those). Staff may delete any
    attempt on their course's challenges; the author may delete their own while
    the challenge is visible to them. Anyone else: Forbidden, as for reading.
    Archiving is *not* checked here: it is a 200 alert, not a refusal page,
    so the route asks `query_effective_archived_at` itself when this returns False.
    """
```

It goes through `effective_challenge_role`, so administrators count as staff and the role is the
course's. A former student who has left the course (role `None`) can't delete their old attempts.
That follows "non-members are shut out of a course's contents", and it keeps the gate the same as
for submitting.

### 4. One shared delete in the web layer (`cocco/web/challenges.py`)

All three routes funnel into one private helper, so the authorization, archive check, lock and log
are written once:

```python
async def _delete_attempt(db, user, submission) -> str | None:
    """Delete `submission` for `user`. None on success, else the alert text.
    Commits. The caller has already 404'd a missing row and checked any path
    ids against it."""
```

It does the following, in order:
1. `is_staff = await authorize_submission_delete(...)`
2. if not staff and `query_effective_archived_at` is set: return "This challenge is archived. Your
   attempts are kept as they are."
3. `delete_student_submission`, and on False return the "judge is running this attempt" text
   (`post_reference_delete`'s wording)
4. `db.commit()`
5. **Log** (`logging.md`): `logger.info` on `cocco.web.challenges` with `actor_id`, `by_author`
   (bool), `course_id`, `challenge_id`, `author_id`, `submission_id`, `attempt`, `filename`, `status`
   and `score`. With a hard delete, this line is the only trace, and it is how staff can answer "my
   best attempt vanished".

### 5. Routes

All three are `POST`s, and each answers in the shape its page already uses.

**a. Staff view of one student**
`POST /courses/{course_id}/{challenge_id}/students/{student_id}/submissions/{submission_id}/delete`.
It depends on `ChallengeEditor`, which resolves the role from `course_id` and checks
`challenge_in_course` (the course-keyed authorization memory).
- The row must exist and have `challenge_id == challenge_id` and `user_id == student_id`, else 404.
  Without this, staff of one course could name their own course and delete another course's
  attempts.
- It answers with the staff rows (`f-submissions.jinja`, see step 6) plus the alert, sent OOB.

**b. Student's own history**
`POST /courses/{course_id}/{challenge_id}/submissions/{submission_id}/delete`.
It depends on `ChallengeViewer`, the same gate as `post_submission` (enrollment and visibility, keyed
on the course in the path).
- The row must exist with `challenge_id == challenge_id`, else 404. `_delete_attempt`'s
  authorization then refuses anyone who isn't the author or staff.
- It answers with the student's rows plus the alert, sent OOB.
- Route order: this is a POST, five segments ending `/delete`, and the existing
  `POST /courses/{course_id}/{challenge_id}/submissions` has four. Nothing collides, and
  `test_no_route_is_shadowed_by_an_earlier_one` covers it.

**c. Submission page**
`POST /submissions/{submission_id}/delete`, flat like `get_submission`, since the id determines the
challenge.
- 404 for a missing row, then `_delete_attempt`.
- **Refused**: 200 with `f-edit-result.jinja` into `#submission-alert` (step 6).
- **Success**: `204` + `HX-Redirect`, because the page no longer exists. Where it goes:
  - the viewer is the author: the challenge page (`get_challenge`), whose history no longer lists the
    attempt;
  - staff deleting someone else's attempt: that student's page (`get_challenge_student`), **unless**
    the page would now 404. That happens when the student is not enrolled and this was their last
    attempt, which is `get_challenge_student`'s own rule. In that case it goes to the standings
    (`get_challenge`). Decide this with the same two reads that route makes (`query_user_role`,
    `query_user_submissions`), or a small helper both share, so the two can't disagree.

  There is no flash mechanism, so the landing page shows no "deleted" message. The row being gone
  is the feedback. Don't add flash messages for this.

#### Where the alert goes on the history pages

Both history pages have one live region, `<tbody id="submission-history">`, polled every 2s. Per "a
page with mutations has one swap target", the row Delete's `hx-target` is `#submission-history`
(`innerHTML`), and the response is the rows. The alert can't sit inside the `tbody`, because the next
poll would wipe it within 2s. So:
- `challenge-student.jinja` gets `<div id="attempts-alert"></div>` above the table, outside the
  polled region.
- `challenge.jinja` already has a result slot for `post_submission`'s `f-submit-result.jinja`. If it
  sits outside the `tbody`, reuse it as the target. Otherwise add `#attempts-alert` there too. Keep
  it one id on both pages so the fragment doesn't need to know which page it is on.
- The delete responses render the rows **plus** an out-of-band
  `<div id="attempts-alert" hx-swap-oob="true">…f-edit-result…</div>`, behind an `{% if alert %}`
  switch on the `_navbar-identity.jinja` `{% if oob %}` precedent. Polls never pass it, so they
  never touch the alert.

### 6. Templates

**`f-submissions.jinja`** (both history pages):
- A context value `delete_url_for` (or a prebuilt per-row URL map) decides whether there is a Delete
  column and where each button posts:
  - staff fragment and route (a): route (a)'s URL with `student_id`;
  - student fragment and route (b): route (b)'s URL, **only** when the challenge is not archived;
  - absent: no column, as today.

  Build URLs with `url_for` and the route name, never by string assembly. `get_fragment_submissions`
  has only `challenge_id` in its path, so it has to look up `course_id` (it is on the challenge row)
  and the archived state (`query_effective_archived_at`). Both are one cheap read per 2s poll. If
  that is unwanted, the page can pass them as `hx-vals`, but a server-side read is simpler and can't
  be spoofed into showing a button. The route re-checks anyway, since the button is presentation.
- Delete cell: `<td class="text-right" onclick="event.stopPropagation()">` with
  `<form class="inline" hx-post="…" hx-target="#submission-history" hx-swap="innerHTML" hx-confirm="…">`
  and `<button class="btn btn-xs btn-ghost text-error">Delete</button>`. The `stopPropagation` is
  required: the row's `onclick="location.href=…"` would otherwise navigate to the submission on the
  same click.
- Running rows: the button is `disabled` with `title="Being judged — try again in a moment"`.
- Confirm text: `Delete attempt #{{ attempt }} ({{ filename }}) and its results? This can't be undone. Later attempts are renumbered.`
  When `is_best`, add `It is the attempt that counts; the next best one will take its place.` Jinja's
  attribute escaping keeps a filename with quotes safe.
- The empty-state `colspan` follows the column count.

**`challenge-student.jinja` / `challenge.jinja`**: an empty `<th class="w-20"></th>` when the column
is present (the page knows the same thing the fragment does: staff, or not archived), plus the
`#attempts-alert` slot.

**`submission.jinja`**:
- `get_submission` passes `can_delete`, computed from the same rule as `authorize_submission_delete`
  without raising: not a reference, and staff or (author and not archived). Hiding the button is
  presentation; the route decides.
- A `Delete` button (`btn btn-sm btn-ghost border border-base-300 text-error`) in the header next to
  the existing links:
  `hx-post="{{ url_for('post_submission_delete', submission_id=submission.id) }}" hx-target="#submission-alert" hx-confirm="…"`,
  with the same confirm text as the rows.
- `<div id="submission-alert"></div>` under the header, outside the polled
  `f-submission-results` region.
- The running state is only in the polled fragment, so the header button isn't disabled while
  running. The route's alert covers that case.

### 7. Effects elsewhere: verify, don't change

These are all computed per request from `submission` rows, so they follow the delete with no code
changes. Each gets a test in step 9:
- `query_user_submissions`: `is_best` moves to the next best attempt and attempt numbers close up,
  on both history pages and in the submission page heading.
- `query_challenge_standings`: the student's best and attempt count change. A non-enrolled student
  whose last attempt goes drops out, and `get_challenge_student` 404s for them (hence route (c)'s
  redirect rule).
- `query_challenge_leaderboard`: the entry goes, or falls back to the next cleared attempt.
- People page `n_submissions`.
- `/submissions/{id}` and its polled `f-submission-results` for the deleted id: 404 from the
  existing `None` checks. Another tab still polling sees the poll fail quietly.
- `count_testcase_outcomes`: deleting outcomes can make a retired test case deletable again. That is
  correct.

### 8. Docs, rules and changelog

- `cocco/docs/students.md`, `{#reading-results}`: how to delete one of your attempts (the row button
  or the submission page), that it is permanent, that later attempts renumber, that a running one
  can't be deleted, that archived challenges keep your attempts as they are, and that staff can
  delete attempts too.
- `cocco/docs/submissions.md`, `{#statuses}`: one line saying a running submission can't be deleted
  until it finishes.
- `cocco/docs/challenges.md`, `{#standings}` (or a new `{#delete-attempt}` right after it): staff can
  delete any student's attempt from the student page or the submission page. If a new `{#id}` gets a
  ? button, follow `docs.md` and its tests.
- `.claude/rules/domain-rules.md`:
  - the bullet "Deleting a challenge is the one place a submission is destroyed" becomes the list of
    places (the challenge and course cascade, `delete_reference`, `delete_student_submission`), with
    the shared lock-then-refuse-if-running helper and "no files to unlink";
  - the block bullet gets one line: a block or unenrollment still retracts nothing, and deleting an
    attempt is a deliberate act by its author or staff.
- `.claude/rules/pages.md`:
  - *Challenge and submission pages*: the Delete on both histories and the submission page, the OOB
    `#attempts-alert`, and the redirect targets;
  - *Archiving*: "exactly three enforcement points" becomes four, adding the author's attempt delete.
- `.claude/rules/authorization.md`: `authorize_submission_delete` next to `authorize_submission`.
- `CHANGELOG.md`: one entry under the unreleased section.

### 9. Tests

**Repository** (`cocco/test_repository.py`, next to the `delete_reference` tests):
- deletes the submission and only its outcomes; the same student's other attempts and other
  students' attempts are untouched;
- refuses (False, nothing changed) when `running`; deletes when `queued`;
- refuses a reference and a missing id;
- `delete_reference`'s existing tests still pass after the refactor;
- `query_user_submissions` after a delete: `attempt` renumbered densely, `is_best` moved.

**Authorization** (unit-level, `authorize_submission_delete`):
- teacher, collaborator and administrator: allowed, `True`;
- author: allowed, `False`;
- another student on the course: Forbidden;
- the author after being unenrolled: Forbidden;
- the author on a hidden challenge: refused like reading;
- a reference: 404, for staff too.

**Routes** (a new `cocco/test_delete_attempt_routes.py`, `world` fixture style):
- (a) staff page:
  - a teacher deletes: 200, the rows lack the filename, the OOB alert is present, and the row is gone
    from the DB;
  - staff of **another course**, with their own course id in the path: 404;
  - a `student_id` / `challenge_id` that doesn't match the row: 404;
  - a student posting to it: refused by `ChallengeEditor`.
- (b) own history:
  - the author deletes: 200 with rows and OOB alert;
  - another student's submission id: refused, and the row is still there;
  - on an **archived** challenge (and on a challenge under an archived course): the alert, and the
    row is still there;
  - a non-member: refused by `ChallengeViewer`;
  - a blocked author: refused.
- (c) submission page:
  - the author: 204 with `HX-Redirect` to the challenge page;
  - staff deleting someone else's: 204 to the student's page;
  - staff deleting the last attempt of a non-enrolled student: 204 to the standings;
  - another student: 403;
  - a reference id: 404;
  - an archived challenge for the author: 200 alert; for staff: deleted.
- all three: a running submission gets 200 with the "judge is running" alert and the row stays
  (parametrize over the three routes, like `test_rerun_and_delete_refuse_while_running`);
- rendering:
  - the staff fragment has Delete buttons;
  - the student fragment has them on an open challenge and **not** on an archived one;
  - the student fragment never renders a staff-route URL;
  - `submission.jinja` shows Delete for author and staff, and not for a reference or for a student
    viewing a `source`-visible reference;
  - assert on the `hx-post` URL, not on styling;
- effects: deleting the best attempt makes the next one best in standings and on the leaderboard;
- a log record is emitted with `actor_id` and `by_author` (caplog);
- `test_no_route_is_shadowed_by_an_earlier_one` still passes.

No integration (isolate) tests are needed. Outcomes are inserted directly, as the reference tests
do.

### 10. Manual check

`just web` against the dev DB:
- As staff, from the standings, delete a non-best and then the best attempt on a student's page.
  Check the confirm text, the alert, the renumbering, the best highlight moving and the standings.
  Check that clicking Delete doesn't open the submission.
- As a seeded student, delete one of your own attempts from the challenge page and another from its
  submission page, and check that you land back on the challenge.
- Archive the challenge: the student's buttons disappear, and the staff's stay.
- With `just judge` stopped, queue a submission and delete it while queued. Then start the judge and
  check that it neither crashes nor picks the row up.

## Order of work

1. Repository refactor and `delete_student_submission`, with repository tests.
2. `authorize_submission_delete`, `_delete_attempt`, and route (a) with the staff templates and tests.
3. Route (b) with the student history templates, the archive enforcement and tests.
4. Route (c) with the submission page button, redirects and tests.
5. Docs, rules and changelog.

One commit per step.

## Out of scope

- Bulk delete ("delete all of this student's attempts"), and deleting directly from the standings.
- Soft delete or undo.
- A flash message on the page a redirect lands on.
- A cap on how many attempts a student may delete, or a "deleted N attempts" counter for staff.

## Implementation summary (2026-12-03)

Implemented in five commits, `f943917`..`7068c20`, after the user confirmed decisions 2 (hard
delete) and 3 (attempt numbers close up). 1505 non-integration and 66 integration tests pass.

| Step | Commit | What landed |
|---|---|---|
| 1 | `f943917` | `_delete_submission_unless_running` under `delete_reference` and the new `delete_student_submission`; `delete_challenge`'s docstring; repository tests. |
| 2 | `83741a7` | `authorize_submission_delete`, `_delete_attempt` (archive alert, running alert, commit, log), route (a) `post_student_submission_delete`, the `delete_url_for` Delete column in `f-submissions.jinja`, `#attempts-alert` on `challenge-student.jinja`; new `cocco/test_delete_attempt_routes.py`. |
| 3 | `7424fa1` | Route (b) `post_submission_delete_own`, `_own_rows` shared by the student poll and the route, `query_challenge_course_id`, `#attempts-alert` and the column header on `challenge.jinja`. |
| 4 | `11e3260` | Route (c) `post_submission_delete`, `can_delete` and the header button on `submission.jinja`, `#submission-alert`, `_on_the_standings` extracted from `get_challenge_student`. |
| 5 | `7068c20` | `students.md#reading-results`, `submissions.md#statuses`, `challenges.md#standings`; `domain-rules.md`, `pages.md`, `authorization.md`; CHANGELOG. |

Steps 1–9 of the plan's *Steps* map onto these five as its *Order of work* says. Section 2 needed
no change: `query_submission` already returned every column the routes use.

**Where the implementation differs from the plan above:**

- **The history alert is an `<hx-partial hx-target="#attempts-alert">`, not an
  `hx-swap-oob` `<div>`.** htmx 4 parses a response inside `<template>`. A leading `<div>`
  switches the parser to "in body", and every `<tr>` after it is dropped (checked with parse5),
  so the rows would vanish until the next poll. A `<template>` is legal among rows.
- **The log field is `attempt_filename`, not `filename`.** `filename` is a `LogRecord`
  attribute, and passing it in `extra` raises `KeyError`.
- **`challenge.jinja` has its own `#attempts-alert`** in the history card; it doesn't reuse
  `#submit-result`, which sits in the Submit card that an archived challenge doesn't render.
- **The submission page's confirm text omits "It is the attempt that counts…"**, since
  `query_submission` doesn't compute `is_best`.
- **The student fragment's course id** comes from a new one-column read,
  `query_challenge_course_id`, as nothing existing returned it alone.
- **Route (b) sits beside route (a)** in `challenges.py`, not beside `post_submission`, so both
  deletes and `_delete_attempt` are together.
- **Staff docs extend `{#standings}`**; no `{#delete-attempt}` section and no new `?` button.

**Not verified here:** the manual check (step 10) wasn't run: no browser click-through of the
confirm texts, the alerts, the `<hx-partial>` swap, the row's `stopPropagation`, or deleting a
queued row with the judge stopped and then started. The tests run against the `compose.yaml`
Postgres, because `pg-start` needs a `PGDATA` this checkout doesn't set.
