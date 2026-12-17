"""Downloading the log (#42; from the More screen since #310): the CSV and the Excel file,
also for a baby whose name is in Hebrew (#61)."""

import csv
import io
import json
import re
from datetime import timedelta

import pytest
from openpyxl import load_workbook
from playwright.sync_api import expect

from tests.e2e.harness import STATIC, App, days_ago_at, en


def test_export_csv_and_excel(app: App) -> None:
    family = app.new_family("Export Baby")
    # Each time worked out once: around midnight, two calls could land on different days.
    day3 = days_ago_at(3, 0)
    first = day3 + timedelta(hours=9)
    family.api.add_sleep(family.baby_id, first, first + timedelta(minutes=75))
    family.api.add_sleep(
        family.baby_id, day3 + timedelta(days=1, hours=13), day3 + timedelta(days=1, hours=14)
    )
    page = app.open(family.parent)
    page.click("#log-btn")
    # Both sleeps on the week's bars (#312: the list shows the tapped day).
    expect(page.locator("#log-week .bar-seg")).to_have_count(2)
    page.click("#tab-more")  # the downloads are on More (#310)

    with page.expect_download() as got:
        page.click("#export-csv-btn")
    download = got.value
    assert download.suggested_filename.endswith(".csv")
    text = download.path().read_bytes().decode("utf-8-sig")
    rows = list(csv.reader(io.StringIO(text)))
    assert len(rows) == 1 + 2  # a header and the two sleeps
    assert first.strftime("%Y-%m-%d %H:%M") in text
    expect(page.locator("#toast")).to_have_text(en("log.csvDownloaded"))

    with page.expect_download() as got:
        page.click("#export-btn")
    xlsx = got.value
    assert xlsx.suggested_filename.endswith(".xlsx")
    # Playwright saves downloads without their extension: read the bytes.
    book = load_workbook(io.BytesIO(xlsx.path().read_bytes()), read_only=True)
    assert book.sheetnames  # a real workbook
    expect(page.locator("#toast")).to_have_text(en("log.excelDownloaded"))


_HE: dict[str, str] = json.loads((STATIC / "locales" / "he.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("lang", ["en", "he"])
def test_export_of_a_hebrew_named_baby(app: App, lang: str) -> None:
    """A Hebrew baby name used to make the download a 500 (#61). Now both files download at
    360 px, saved under the Hebrew name (from ``filename*``), in English and in Hebrew."""
    family = app.new_family("נועה")  # synthetic name
    # Three days ago, like the test above: older than a day, so the main screen asks no
    # "Did you forget to log a sleep?" question that would cover the Log button.
    start = days_ago_at(3, 9)
    family.api.add_sleep(family.baby_id, start, start + timedelta(minutes=50))
    page = app.open(family.parent, lang=lang)
    page.click("#log-btn")
    expect(page.locator("#log-week .bar-seg")).to_have_count(1)
    page.click("#tab-more")  # the downloads are on More (#310)
    keys = ("log.csvDownloaded", "log.excelDownloaded")
    words = _HE if lang == "he" else {k: en(k) for k in keys}

    with page.expect_download() as got:
        page.click("#export-csv-btn")
    assert re.fullmatch(r"נועה-sleep-log-\d{4}-\d{2}-\d{2}\.csv", got.value.suggested_filename)
    expect(page.locator("#toast")).to_have_text(words["log.csvDownloaded"])

    with page.expect_download() as got:
        page.click("#export-btn")
    xlsx = got.value
    assert re.fullmatch(r"נועה-sleep-log-\d{4}-\d{2}-\d{2}\.xlsx", xlsx.suggested_filename)
    book = load_workbook(io.BytesIO(xlsx.path().read_bytes()), read_only=True)
    assert book.sheetnames
    expect(page.locator("#toast")).to_have_text(words["log.excelDownloaded"])
