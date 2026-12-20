"""A real worker process for test_postgres to kill in the middle of a job."""

import time
from datetime import timedelta

from sqlalchemy.orm import Session

from app.database.session import get_session_opener
from app.modules.events import queue
from app.modules.events.models import Job
from app.worker import run_next
from tests.test_worker import write_task


def write_task_then_hang(db: Session, job: Job) -> None:
    write_task(db, job)
    print("written", flush=True)
    time.sleep(120)


if __name__ == "__main__":
    queue.LEASE = timedelta(seconds=3)
    run_next(get_session_opener(), {"k": write_task_then_hang})
