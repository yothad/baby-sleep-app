"""Render's bandwidth and running hours per service and UTC day (#382, "3. Usage by service").

Definitions: ``docs/PROJECT_METRICS.md``, "Usage by service". The two services are
``baby-sleep`` (``prod``) and ``baby-sleep-staging`` (``dev``), as in ``render.yaml``.

**Running hours come from CPU samples, not from the instance count (#410).** Render's
instance-count metric has no data at all for these two services, asleep or awake. Its CPU
metric has one series per instance, with a point for every sample while that instance runs
and none while the service sleeps. So each (instance, sample time) is one sample length of
running; how much CPU was used doesn't matter.

**Checked against Render (#410, 22 Dec 2026, read-only):** through Render's MCP server,
which passes these requests on to the same API: the shape of the CPU answer (labels
``instance``, ``service``, ``resource``), its 300 s step over 7 days, the empty instance
count, and bandwidth hourly in ``mb``, each value the traffic of its own hour. The paths and
the parameters' names are those of Render's own API client (``render-oss/render-mcp-server``).

What is still assumed, and only the comparison with Render's own usage page can show:

- two instances at once (a deploy may start the new one before the old one stops) count
  twice, because each uses instance hours. How Render bills such an overlap wasn't
  confirmed, and no overlap showed in the week that was checked;
- a sample stands for a whole 5 minutes. A service that wakes up often loses up to one
  sample per wake-up, so its hours are slightly too low;
- a point's timestamp is in the interval it describes (if it is stamped at the end, 5
  minutes a day are on the next day).

Wrong assumptions that **fail loudly** (the source ends red with a short message, and its
earlier rows stay): the paths, the parameters, the shape of the answers, a CPU series that
doesn't name its instance, an unknown unit of bandwidth, a key that may not ask, and samples
closer together or further apart than was asked for (``sample_step``).

One assumption no longer matters: how long Render keeps its metrics. If it keeps fewer
than ``tuning.RENDER_RECOMPUTE_DAYS`` days, the days it no longer returns are **left as
they were stored**, not replaced with nothing (``keep_days_before_first_row``).

The key needs **Monitoring: Read** only (docs/MCP.md: a key with "Services: Read" could
also read the services' environment variables, production's secrets among them). So the
services aren't looked up by name: their ids (``srv-...``, in each service's URL on
Render) are given as settings.

The API key is sent to ``api.render.com`` only, in the ``Authorization`` header, and
only GET requests are made. Nothing here follows a URL that an answer names.
"""

import re
from collections import Counter, defaultdict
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


class Label(_RenderModel):
    field: str
    value: str


class Series(_RenderModel):
    """One line of a metric: what it is about, its unit and its values over time."""

    labels: list[Label] = []
    unit: str | None = None
    values: list[Point] = []

    @property
    def instance(self) -> str | None:
        """The instance this line is about, or None when Render doesn't say."""
        return next((x.value for x in self.labels if x.field == "instance"), None)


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

    def cpu(
        self, service_id: str, start: datetime, end: datetime, sample_seconds: int
    ) -> list[Series]:
        """The CPU use of each instance of a service, one series per instance."""
        # AVG is what the checked request sent; the values themselves aren't used.
        extra = {"resolutionSeconds": sample_seconds, "aggregationMethod": "AVG"}
        return self._series("/metrics/cpu", service_id, start, end, extra)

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


def running_samples(series: list[Series]) -> set[tuple[str, datetime]]:
    """Each (instance, sample time) with a CPU sample: that instance was running then.

    A set, so a sample sent twice counts once, while two instances at the same time
    count as two.
    """
    samples = set()
    for line in series:
        if line.instance is None:
            # One line for the whole service would hide instances that ran at once.
            raise RenderError("Render: a CPU series without its instance")
        samples |= {(line.instance, point.timestamp.astimezone(UTC)) for point in line.values}
    return samples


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
    """Hours each service was running per UTC day: its instances' CPU samples x their length."""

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
            series = self.client.cpu(service_id, start, end, self.sample_seconds)
            step = sample_step(series)
            if step is not None and step != self.sample_seconds:
                # Counting each point as 5 minutes when Render sends one an hour would
                # show a twelfth of the real hours, with nothing to notice it by.
                raise RenderError(
                    f"Render: the CPU metric comes every {step} s, "
                    f"not the {self.sample_seconds} s asked for"
                )
            # A sample at exactly 00:00 is on the day that starts then, and only there.
            per_day = Counter(when.date() for _, when in running_samples(series))
            rows += [
                RenderHoursRow(
                    day=day, environment=environment, hours=round(count * hours_per_sample, 2)
                )
                for day, count in sorted(per_day.items())
                if first_day <= day <= last_day  # Render includes a point at the very end
            ]
        return rows
