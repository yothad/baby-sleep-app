"""Downloading the log from the Log screen (#42): the CSV and the Excel file."""

import csv
import io
from datetime import timedelta

from openpyxl import load_workbook
from playwright.sync_api import expect

from tests.e2e.harness import App, days_ago_at, en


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
    expect(page.locator("#log-list .entry")).to_have_count(2)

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
