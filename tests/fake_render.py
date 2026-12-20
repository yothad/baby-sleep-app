"""A fake Render API for the project-metrics tests (#382). No network.

``FakeRender`` is an ``httpx.MockTransport`` handler that answers the three read-only
calls of ``project_metrics/render.py``: the list of services, and the bandwidth and
instance-count metrics of one service. Its shapes follow what that module assumes of
Render's API, which was **not** checked against the real one (see the module).
"""

from datetime import UTC, datetime
from typing import Any

import httpx

from baby_sleep.project_metrics.render import RenderClient

API_KEY = "rnd_test_key_value"
SERVICE_IDS = {"baby-sleep": "srv-prod0001", "baby-sleep-staging": "srv-dev0001"}


class FakeRender:
    """Render's API in memory. ``fail_with`` makes every call fail with that status."""

    def __init__(self) -> None:
        # service id -> [(timestamp, megabytes or instances)]
        self.bandwidth: dict[str, list[tuple[datetime, float]]] = {}
        self.instances: dict[str, list[tuple[datetime, float]]] = {}
        self.bandwidth_unit = "MB"
        self.services = dict(SERVICE_IDS)
        self.requests: list[httpx.Request] = []
        self.fail_with: int | None = None

    def client(self, api_key: str | None = API_KEY) -> RenderClient:
        return RenderClient(api_key, transport=self.transport())

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.fail_with:
            return httpx.Response(self.fail_with, json={"message": "refused rnd_secret_body"})
        path = request.url.path.removeprefix("/v1")
        if path == "/services":
            listed = [
                {"cursor": "c", "service": {"id": i, "name": n, "ownerId": "tea-1"}}
                for n, i in self.services.items()
            ] + [{"cursor": "d", "service": {"id": "srv-other", "name": "something-else"}}]
            return httpx.Response(200, json=listed)
        if path == "/metrics/bandwidth":
            return self._series(request, self.bandwidth, self.bandwidth_unit)
        if path == "/metrics/instance-count":
            assert int(request.url.params["resolutionSeconds"]) > 0
            return self._series(request, self.instances, "count")
        return httpx.Response(404, json={"message": "not found"})

    @staticmethod
    def _series(
        request: httpx.Request, data: dict[str, list[tuple[datetime, float]]], unit: str
    ) -> httpx.Response:
        params = request.url.params
        start, end = (
            datetime.fromisoformat(params[k].replace("Z", "+00:00"))
            for k in ("startTime", "endTime")
        )
        assert start < end <= datetime(2100, 1, 1, tzinfo=UTC)
        points = [
            {"timestamp": at.isoformat().replace("+00:00", "Z"), "value": value}
            for at, value in data.get(params["resource"], [])
            if start <= at < end
        ]
        body: list[dict[str, Any]] = [
            {"labels": [{"field": "resource", "value": params["resource"]}], "unit": unit,
             "values": points}
        ]  # fmt: skip
        return httpx.Response(200, json=body)
