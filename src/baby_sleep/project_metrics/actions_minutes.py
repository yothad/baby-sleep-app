"""GitHub Actions run time per workflow and UTC day (#382, dashboard "3. Usage by service").

Definitions: ``docs/PROJECT_METRICS.md``, "Usage by service". In short: every **finished**
run of every workflow of the repository, counted on the UTC day it was created, with its
run time: from when the run (its last attempt) started to when it finished. That is the
time the run took, not what GitHub bills: GitHub rounds each job up to a whole minute,
adds jobs that ran side by side, and bills nothing while the repository is public.

Source: GitHub's REST API, with the workflow's own read-only token (``actions: read``).
Stored per day and workflow file (``ci.yml``): counts and minutes only, never a run's
id, branch, commit or author.
"""

from collections import defaultdict
from datetime import UTC, date, timedelta
from decimal import Decimal
from pathlib import PurePosixPath

from pydantic import BaseModel, ConfigDict, PositiveInt

from baby_sleep.project_metrics.agent_tokens import label
from baby_sleep.project_metrics.github import GitHubClient, WorkflowRun

FINISHED = "completed"
# A run with no workflow file (GitHub's own "dynamic" workflows, such as Dependabot's).
NO_FILE = "other"


def workflow_label(path: str | None) -> str:
    """The workflow's file name (``ci.yml``) as a label, or ``other``.

    The file name rather than the workflow's display name: a display name is free text
    ("Project metrics (daily, staging)") and doesn't pass the rule for stored labels.
    """
    return label(PurePosixPath(path).name) if path else NO_FILE


def run_minutes(run: WorkflowRun) -> Decimal | None:
    """A finished run's time in minutes, or None for a run that hasn't finished.

    A run that is waiting or going is counted by a later collector run, when it is done
    (every run recomputes the last 35 days).
    """
    if run.status != FINISHED:
        return None
    started = run.run_started_at or run.created_at
    seconds = max((run.updated_at - started).total_seconds(), 0)
    return Decimal(round(seconds)) / 60


class ActionsMinutesRow(BaseModel):
    """One row of ``metrics.actions_minutes``: one day and workflow."""

    model_config = ConfigDict(frozen=True)

    day: date
    workflow: str
    runs: PositiveInt
    minutes: Decimal


class ActionsMinutesSource:
    """The collector's source for ``metrics.actions_minutes``."""

    name = "actions minutes"
    table = "actions_minutes"
    row_model = ActionsMinutesRow

    def __init__(self, github: GitHubClient) -> None:
        self.github = github

    def rows(self, first_day: date, last_day: date) -> list[ActionsMinutesRow]:
        runs: dict[tuple[date, str], int] = defaultdict(int)
        minutes: dict[tuple[date, str], Decimal] = defaultdict(Decimal)
        for n in range((last_day - first_day).days + 1):
            asked = first_day + timedelta(days=n)
            for run in self.github.workflow_runs(asked):
                took = run_minutes(run)
                # GitHub was asked for this day; a run it places elsewhere isn't counted
                # here, so no run can ever be counted on two days.
                if took is None or run.created_at.astimezone(UTC).date() != asked:
                    continue
                key = (asked, workflow_label(run.path))
                runs[key] += 1
                minutes[key] += took
        return [
            ActionsMinutesRow(
                day=day, workflow=workflow, runs=runs[(day, workflow)],
                minutes=round(minutes[(day, workflow)], 2),
            )
            for day, workflow in sorted(runs)
        ]  # fmt: skip
