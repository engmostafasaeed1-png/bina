"""The shared AI-job failure policy: mark failed only on the final attempt, then re-raise."""

import uuid

import pytest

from app.worker.ai_jobs import INTERNAL_ERROR, JobStepError, run_ai_job
from app.worker.queue import MAX_ATTEMPTS, ClaimedJob


def job(attempts: int) -> ClaimedJob:
    return ClaimedJob(uuid.uuid4(), uuid.uuid4(), "read_letter", uuid.uuid4(), attempts)


@pytest.mark.parametrize(
    ("error", "code"),
    [(JobStepError("timeout"), "timeout"), (RuntimeError("model text"), INTERNAL_ERROR)],
)
async def test_final_attempt_marks_failed_with_a_short_code(error: Exception, code: str) -> None:
    marked: list[str] = []

    async def steps() -> None:
        raise error

    async def mark(j: ClaimedJob, c: str) -> None:
        marked.append(c)

    with pytest.raises(type(error)):
        await run_ai_job(job(1), steps, mark)
    assert marked == []  # a retry comes
    with pytest.raises(type(error)):
        await run_ai_job(job(MAX_ATTEMPTS), steps, mark)
    assert marked == [code]


async def test_a_failing_mark_does_not_hide_the_error() -> None:
    async def steps() -> None:
        raise JobStepError("ai_unavailable")

    async def mark(j: ClaimedJob, c: str) -> None:
        raise OSError("db down")

    with pytest.raises(JobStepError, match="ai_unavailable"):
        await run_ai_job(job(MAX_ATTEMPTS), steps, mark)


async def test_success_marks_nothing() -> None:
    marked: list[str] = []

    async def steps() -> None:
        return None

    async def mark(j: ClaimedJob, c: str) -> None:
        marked.append(c)

    await run_ai_job(job(MAX_ATTEMPTS), steps, mark)
    assert marked == []
