"""Render's bandwidth and running hours per service and UTC day (#382, "3. Usage by service").

Definitions: ``docs/PROJECT_METRICS.md``, "Usage by service". The two services are
``baby-sleep`` (``prod``) and ``baby-sleep-staging`` (``dev``), as in ``render.yaml``.

**Not verified against Render (#382).** This module was written from memory of Render's
public API reference, without a Render API key and without being able to open the
reference from the build session. What it assumes is checked at the first real run, and
**not every wrong assumption shows itself**. Until the first run's numbers were compared
with Render's own usage page, the two charts are unconfirmed.

Wrong assumptions that **fail loudly** (the source ends red with a short message, and
its earlier rows stay):

- ``GET /v1/metrics/bandwidth`` and ``GET /v1/metrics/instance-count`` exist and take
  ``resource`` (the service id), ``startTime`` and ``endTime`` (RFC 3339), the second
  also ``resolutionSeconds``;
- they answer a list of series ``{"unit": ..., "values": [{"timestamp", "value"}]}``;
- a key with only Monitoring: Read may ask them;
- bandwidth comes in a unit this module knows (bytes, KB, MB, GB);
- the instance count comes at the sample length that was asked for: if its points are
  closer together or further apart (Render ignoring ``resolutionSeconds``), the source
  fails rather than count each point as 5 minutes (``sample_step``).

Wrong assumptions that would give **wrong numbers with a green run**: nothing in the
code can notice them, only the comparison with Render's page can:

- a bandwidth value is the traffic **of its own interval**. If it is a running total,
  the day's sum is far too high;
- a free service that is asleep has an instance count of 0. If Render reports 1 while it
  sleeps, the hours are too high (up to 24 a day);
- a point's timestamp is in the interval it describes (a point stamped at the end of its
  interval would put the last minutes of a day on the next day).

One assumption no longer matters: how long Render keeps its metrics. If it keeps fewer
than ``tuning.RENDER_RECOMPUTE_DAYS`` days, the days it no longer returns are **left as
they were stored**, not replaced with nothing (``keep_days_before_first_row``).

The key needs **Monitoring: Read** only (docs/MCP.md: a key with "Services: Read" could
also read the services' environment variables, production's secrets among them). So the
services aren't looked up by name: their ids (``srv-...``, in each service's URL on
Render) are given as settings. Whether Render's metrics API accepts a key with only that
right is part of what isn't verified.

The API key is sent to ``api.render.com`` only, in the ``Authorization`` header, and
only GET requests are made. Nothing here follows a URL that an answer names.
"""

import re
from collections import defaultdict
from collections.abc import Callable, Mapping
from datetime import UTC, date, datetime
from decimal import Decimal
from itertools import pairwise
from typing import Any

import httpx
from pydantic import BaseModel, ConfigDict, TypeAdapter, ValidationError

from baby_sleep import tuning
from baby_sleep.project_metrics.agent_tokens import label
from baby_sleep.project_metrics.app_usage import Environment, day_bounds
from baby_sleep.project_metrics.collector import NotConfiguredError, SourceError

RENDER_API = "https://api.render.com/v1"
# The environment variable that holds the API key (the workflow's secret RENDER_API_KEY).
API_KEY_VARIABLE = "RENDER_API_KEY"
# The environment variable that holds each service's id (the same names as the agents'
# cloud environment uses, docs/MCP.md): ``baby-sleep`` is prod, ``baby-sleep-staging`` dev.
SERVICE_ID_VARIABLES: dict[Environment, str] = {
    "prod": "RENDER_PRODUCTION_SERVICE_ID",
    "dev": "RENDER_STAGING_SERVICE_ID",
}
# What a Render service id looks like. Checked before it is sent anywhere.
SERVICE_ID = re.compile(r"^srv-[a-z0-9]{6,40}$")

# How many megabytes (decimal, like Render's own bandwidth numbers) one unit is.
MEGABYTES_PER_UNIT: dict[str, Decimal] = {
    "b": Decimal("0.000001"),
    "bytes": Decimal("0.000001"),
    "kb": Decimal("0.001"),
    "kilobytes": Decimal("0.001"),
    "mb": Decimal(1),
    "megabytes": Decimal(1),
    "gb": Decimal(1000),
    "gigabytes": Decimal(1000),
}


class RenderError(SourceError):
    """Render couldn't be reached, refused, or answered something unexpected.

    The message names the request and the status code only: never the key or a body.
    """


class _RenderModel(BaseModel):
    """Render sends more fields than these; the extra ones are ignored."""

    model_config = ConfigDict(extra="ignore", frozen=True)


class Point(_RenderModel):
    timestamp: datetime
    value: float


class Series(_RenderModel):
    """One line of a metric: its unit and its values over time."""

    unit: str | None = None
    values: list[Point] = []


class RenderClient:
    """The two read-only GET calls the collector needs from Render's API."""

    def __init__(
        self,
        api_key: str | None,
        service_ids: Mapping[Environment, str | None],
        transport: httpx.BaseTransport | None = None,
        timeout: float = 30.0,
    ) -> None:
        self._configured = bool(api_key)
        self._given_ids = dict(service_ids)
        headers = {"Accept": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        self._http = httpx.Client(
            base_url=RENDER_API, headers=headers, transport=transport, timeout=timeout
        )

    def _get(self, path: str, params: dict[str, Any]) -> Any:
        if not self._configured:
            raise NotConfiguredError(f"{API_KEY_VARIABLE} is not set")
        try:
            response = self._http.get(path, params=params)
        except httpx.HTTPError as e:
            raise RenderError(f"Render: GET {path}: {type(e).__name__}") from e
        if response.is_error:
            raise RenderError(f"Render: GET {path}: {response.status_code}")
        try:
            return response.json()
        except ValueError as e:
            raise RenderError(f"Render: GET {path}: the answer isn't JSON") from e

    def service_ids(self) -> dict[Environment, str]:
        """The id of each of the two services, by environment, from the settings."""
        if not self._configured:
            raise NotConfiguredError(f"{API_KEY_VARIABLE} is not set")
        found: dict[Environment, str] = {}
        for environment, variable in SERVICE_ID_VARIABLES.items():
            service_id = (self._given_ids.get(environment) or "").strip()
            if not service_id:
                raise NotConfiguredError(f"{variable} is not set")
            if not SERVICE_ID.fullmatch(service_id):
                raise RenderError(f"Render: {variable} doesn't look like a service id (srv-...)")
            found[environment] = service_id
        return found

    def bandwidth(self, service_id: str, start: datetime, end: datetime) -> list[Series]:
        return self._series("/metrics/bandwidth", service_id, start, end, {})

    def instance_count(
        self, service_id: str, start: datetime, end: datetime, sample_seconds: int
    ) -> list[Series]:
        extra = {"resolutionSeconds": sample_seconds}
        return self._series("/metrics/instance-count", service_id, start, end, extra)

    def _series(
        self, path: str, service_id: str, start: datetime, end: datetime, extra: dict[str, Any]
    ) -> list[Series]:
        params = {
            "resource": service_id,
            "startTime": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "endTime": end.strftime("%Y-%m-%dT%H:%M:%SZ"),
            **extra,
        }
        return self._parse(list[Series], self._get(path, params), path)

    @staticmethod
    def _parse[T](shape: type[T], data: Any, path: str) -> T:
        """``data`` as ``shape``, or a ``RenderError`` that names the request only."""
        try:
            return TypeAdapter(shape).validate_python(data)
        except ValidationError as e:
            raise RenderError(
                f"Render: GET {path}: unexpected answer ({e.error_count()} errors)"
            ) from e


def utc_now() -> datetime:
    return datetime.now(UTC)


class RenderDayRow(BaseModel):
    model_config = ConfigDict(frozen=True)

    day: date
    environment: Environment


class RenderBandwidthRow(RenderDayRow):
    """One row of ``metrics.render_bandwidth``."""

    megabytes: Decimal


class RenderHoursRow(RenderDayRow):
    """One row of ``metrics.render_hours``."""

    hours: Decimal


class _RenderSource:
    """What the two Render sources share: optional, a short window, one series per service.

    Optional: without ``RENDER_API_KEY`` or a service id the source is skipped, not failed
    (the key is Yotam's choice, #382 "Needs your OK"). The window is short because Render keeps its
    metrics for a short time (``tuning.RENDER_RECOMPUTE_DAYS``).
    """

    optional = True
    recompute_days = tuning.RENDER_RECOMPUTE_DAYS
    # Render may keep fewer days than the window: the days before its first answer keep
    # what an earlier run stored, instead of being replaced with nothing.
    keep_days_before_first_row = True

    def __init__(self, client: RenderClient, now: Callable[[], datetime] = utc_now) -> None:
        self.client = client
        self.now = now

    def _period(self, first_day: date, last_day: date) -> tuple[datetime, datetime]:
        """From the start of ``first_day`` to the end of ``last_day``, never past now."""
        return day_bounds(first_day)[0], min(day_bounds(last_day)[1], self.now())

    @staticmethod
    def _per_day(
        series: list[Series], first_day: date, last_day: date, weight: Decimal
    ) -> dict[date, Decimal]:
        """The sum of ``value x weight`` per UTC day; a day without a value has no entry."""
        totals: dict[date, Decimal] = defaultdict(Decimal)
        for line in series:
            for point in line.values:
                day = point.timestamp.astimezone(UTC).date()
                if first_day <= day <= last_day:
                    totals[day] += Decimal(str(point.value)) * weight
        return totals


def sample_step(series: list[Series]) -> int | None:
    """The seconds between two neighbouring points of a metric, or None if it can't be told.

    The smallest distance between two timestamps of one series: points may be missing
    (larger distances), but none comes more often than the metric's own step.
    """
    steps = []
    for line in series:
        stamps = sorted({point.timestamp for point in line.values})
        steps += [round((b - a).total_seconds()) for a, b in pairwise(stamps)]
    return min(steps) if steps else None


class RenderBandwidthSource(_RenderSource):
    """Megabytes each service sent per UTC day."""

    name = "render bandwidth"
    table = "render_bandwidth"
    row_model = RenderBandwidthRow

    def rows(self, first_day: date, last_day: date) -> list[RenderBandwidthRow]:
        start, end = self._period(first_day, last_day)
        rows = []
        for environment, service_id in sorted(self.client.service_ids().items()):
            totals: dict[date, Decimal] = defaultdict(Decimal)
            for line in self.client.bandwidth(service_id, start, end):
                megabytes = MEGABYTES_PER_UNIT.get((line.unit or "").strip().lower())
                if megabytes is None:
                    # Only a unit that passes the label rule is named in the public log.
                    unit = label(line.unit or "")
                    raise RenderError(f"Render: bandwidth in an unknown unit ({unit})")
                for day, total in self._per_day([line], first_day, last_day, megabytes).items():
                    totals[day] += total
            rows += [
                RenderBandwidthRow(day=day, environment=environment, megabytes=round(total, 3))
                for day, total in sorted(totals.items())
            ]
        return rows


class RenderHoursSource(_RenderSource):
    """Hours each service was running per UTC day: instances x sample length, added up."""

    name = "render hours"
    table = "render_hours"
    row_model = RenderHoursRow

    def __init__(
        self,
        client: RenderClient,
        now: Callable[[], datetime] = utc_now,
        sample_seconds: int = tuning.RENDER_SAMPLE_SECONDS,
    ) -> None:
        super().__init__(client, now)
        self.sample_seconds = sample_seconds

    def rows(self, first_day: date, last_day: date) -> list[RenderHoursRow]:
        start, end = self._period(first_day, last_day)
        hours_per_sample = Decimal(self.sample_seconds) / 3600
        rows = []
        for environment, service_id in sorted(self.client.service_ids().items()):
            series = self.client.instance_count(service_id, start, end, self.sample_seconds)
            step = sample_step(series)
            if step is not None and step != self.sample_seconds:
                # Counting each point as 5 minutes when Render sends one an hour would
                # show a twelfth of the real hours, with nothing to notice it by.
                raise RenderError(
                    f"Render: instance count comes every {step} s, "
                    f"not the {self.sample_seconds} s asked for"
                )
            totals = self._per_day(series, first_day, last_day, hours_per_sample)
            rows += [
                RenderHoursRow(day=day, environment=environment, hours=round(total, 2))
                for day, total in sorted(totals.items())
            ]
        return rows
