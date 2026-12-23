"""A fake Render API for the project-metrics tests (#382). No network.

``FakeRender`` is an ``httpx.MockTransport`` handler that answers the two read-only
calls of ``project_metrics/render.py``: the bandwidth and CPU metrics of one service. Its
shapes are those of Render's real answers, read through its MCP server (#410): one CPU
series **per instance**, points on a grid that starts at ``startTime``, each stamped at the
end of the time it describes, a point exactly at ``endTime`` included, and an instance count
that never has any data.
"""

from datetime import UTC, datetime
from typing import Any

import httpx

from baby_sleep.project_metrics.render import RenderClient

API_KEY = "rnd_test_key_value"
# The two services by environment, as the collector is told them.
SERVICE_IDS = {"prod": "srv-prod0001", "dev": "srv-dev00001"}


class FakeRender:
    """Render's API in memory. ``fail_with`` makes every call fail with that status."""

    def __init__(self) -> None:
        # service id -> [(timestamp, megabytes)]
        self.bandwidth: dict[str, list[tuple[datetime, float]]] = {}
        # service id -> instance -> the times it has a CPU sample for
        self.cpu: dict[str, dict[str, list[datetime]]] = {}
        # The labels of a CPU series that say which instance it is about; ``{}`` is the
        # instance's full name in place. Render's real answers have exactly this one.
        self.instance_labels = {"instance": "{}"}
        self.bandwidth_unit = "MB"
        self.service_ids: dict[str, str | None] = dict(SERVICE_IDS)
        self.requests: list[httpx.Request] = []
        self.fail_with: int | None = None

    def client(self, api_key: str | None = API_KEY) -> RenderClient:
        return RenderClient(api_key, self.service_ids, transport=self.transport())  # type: ignore[arg-type]

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.fail_with:
            return httpx.Response(self.fail_with, json={"message": "refused rnd_secret_body"})
        path = request.url.path.removeprefix("/v1")
        service_id = request.url.params["resource"]
        if path == "/metrics/bandwidth":
            points = self.bandwidth.get(service_id, [])
            return httpx.Response(
                200, json=[self._series(request, points, self.bandwidth_unit, {})]
            )
        if path == "/metrics/cpu":
            assert int(request.url.params["resolutionSeconds"]) > 0
            series = [
                self._series(
                    request,
                    [(when, 0.002) for when in times],
                    "cpu",
                    {
                        field: value.format(f"{service_id}-{instance}")
                        for field, value in self.instance_labels.items()
                    },
                )
                for instance, times in self.cpu.get(service_id, {}).items()
            ]
            series = [line for line in series if line["values"]]
            if "aggregationMethod" in request.url.params:
                # As the real one (seen 23 Dec 2026): any method, AVG too, folds all the
                # instances into one series that names none of them.
                times = {point["timestamp"]: point for line in series for point in line["values"]}
                merged = [times[when] for when in sorted(times)]
                series = [{"labels": [], "unit": "cpu", "values": merged}] if merged else []
            return httpx.Response(200, json=series)
        if path == "/metrics/instance-count":
            return httpx.Response(200, json=[])  # as the real one, asleep or awake (#410)
        return httpx.Response(404, json={"message": "not found"})

    @staticmethod
    def _series(
        request: httpx.Request,
        points: list[tuple[datetime, float]],
        unit: str,
        labels: dict[str, str],
    ) -> dict[str, Any]:
        params = request.url.params
        start, end = (
            datetime.fromisoformat(params[k].replace("Z", "+00:00"))
            for k in ("startTime", "endTime")
        )
        assert start < end <= datetime(2100, 1, 1, tzinfo=UTC)
        return {
            "labels": [
                {"field": field, "value": value}
                for field, value in {**labels, "resource": params["resource"]}.items()
            ],
            "unit": unit,
            "values": [
                {"timestamp": at.isoformat().replace("+00:00", "Z"), "value": value}
                for at, value in points
                if start <= at <= end
            ],
        }
