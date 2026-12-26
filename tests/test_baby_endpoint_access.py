"""Every baby endpoint uses ``read_access`` or ``write_access`` (CLAUDE.md rule 3, #277).

The reviewer used to check this by reading each diff; this test checks it on every PR. It
walks every API route the app serves (``served_api_routes``: the routers' routes and the
routes defined in ``main.py``), keeps those whose path has ``{baby_id}``, and looks for
``read_access`` or ``write_access`` anywhere in the route's dependency tree (a dependency of a
dependency counts). A new baby endpoint that forgets it fails here, naming its method and path.

A route that is deliberately different goes in ``EXCEPTIONS`` with a one-line reason. The list
is checked too: an entry fails when its route is gone, when it now uses ``read_access`` /
``write_access`` (no stale entries), or when it has no access dependency at all.

Which of the two is the right one for each route is not checked here (the reviewer reads
that); writes to the sleep log are: ``tests/test_consultant_never_writes.py``. Routes that get
the baby another way than ``{baby_id}`` in the path (``/api/babies``, ``/api/invitations/...``,
``/api/me``) are out of scope. No database and no browser: only the app's route table.
"""

from collections.abc import Callable
from typing import Any

import pytest
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute

from baby_sleep.deps import get_current_user, member_access, read_access, write_access
from baby_sleep.main import create_app
from tests.helpers import served_api_routes

ACCESS: frozenset[Callable[..., Any]] = frozenset({read_access, write_access})

MEMBERS_ROUTE = "/api/babies/{baby_id}/members/{member_id}"

# (method, path) -> why it doesn't use read_access / write_access. Each one must still use
# member_access. A new entry needs Yotam's OK: it changes who can reach the route.
EXCEPTIONS: dict[tuple[str, str], str] = {
    ("PATCH", MEMBERS_ROUTE): "an ended consultant can still see and extend the end date",
    ("DELETE", MEMBERS_ROUTE): "an ended consultant can still leave the family",
}

# Routes the test must have checked, so it can't pass by finding nothing.
KNOWN: frozenset[tuple[str, str]] = frozenset(
    {
        ("GET", "/api/babies/{baby_id}/sleep/status"),
        ("POST", "/api/babies/{baby_id}/sleep/start"),
        ("GET", "/api/babies/{baby_id}/members"),
        ("GET", "/api/babies/{baby_id}/stats"),
    }
)


def dependency_calls(dependant: Dependant) -> set[Callable[..., Any]]:
    """Every function in the dependency tree under ``dependant``, at any depth."""
    calls: set[Callable[..., Any]] = set()
    for sub in dependant.dependencies:
        if sub.call is not None:
            calls.add(sub.call)
        calls |= dependency_calls(sub)
    return calls


def baby_routes() -> dict[tuple[str, str], APIRoute]:
    """Every (method, path) the app serves whose path has ``{baby_id}``, and its route."""
    return {
        (method, path): route
        for path, route in served_api_routes(create_app())
        if "{baby_id}" in path
        for method in route.methods or ()
    }


ROUTES = baby_routes()


def test_the_known_baby_routes_are_checked() -> None:
    missing = KNOWN - ROUTES.keys()
    assert not missing, f"not found among the app's routes: {sorted(missing)}"


@pytest.mark.parametrize("key", sorted(ROUTES.keys() - EXCEPTIONS.keys()), ids=" ".join)
def test_every_baby_route_uses_read_or_write_access(key: tuple[str, str]) -> None:
    method, path = key
    calls = dependency_calls(ROUTES[key].dependant)
    assert calls & ACCESS, (
        f"{method} {path} has neither read_access nor write_access among its dependencies "
        "(CLAUDE.md rule 3). Add one, or list the route in EXCEPTIONS with a reason."
    )


@pytest.mark.parametrize("key", sorted(EXCEPTIONS), ids=" ".join)
def test_each_exception_is_still_needed(key: tuple[str, str]) -> None:
    method, path = key
    assert key in ROUTES, f"{method} {path} is listed in EXCEPTIONS but the app doesn't serve it"
    calls = dependency_calls(ROUTES[key].dependant)
    assert not calls & ACCESS, (
        f"{method} {path} now uses read_access / write_access: remove it from EXCEPTIONS"
    )
    assert member_access in calls, f"{method} {path} is excepted but has no access check at all"


def test_dependency_calls_finds_a_dependency_of_a_dependency() -> None:
    """``member_access`` itself depends on ``get_current_user``: found one level down."""
    route = ROUTES[("PATCH", MEMBERS_ROUTE)]
    direct = {d.call for d in route.dependant.dependencies}
    assert get_current_user not in direct
    assert get_current_user in dependency_calls(route.dependant)
