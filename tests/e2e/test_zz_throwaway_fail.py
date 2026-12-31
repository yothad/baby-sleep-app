"""Throwaway (#559 slice 2): fails on purpose to check CI's re-run with a trace. Never merged."""

from tests.e2e.harness import App


def test_throwaway_fails(app: App) -> None:
    page = app.open()
    assert page.title() == "not the title"
