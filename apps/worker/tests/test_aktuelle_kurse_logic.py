"""Unit tests for the pure report logic, using values from a real PDF."""

import json

import pytest

from worker.workflows.aktuelle_kurse_logic import (
    HoldingsExtraction,
    PositionRaw,
    Snapshot,
    compute_changes,
    extraction_to_snapshot,
    parse_decimal_de,
    parse_nominal_de,
    render_report_html,
    render_report_md,
    snapshot_from_report_html,
)


def test_parse_decimal_de_german_and_dot_decimal() -> None:
    assert parse_decimal_de("1.234.567,89") == 1234567.89
    assert parse_decimal_de("142,65") == 142.65
    assert parse_decimal_de("278.900000") == 278.9
    assert parse_decimal_de("223.858,73") == 223858.73
    assert parse_decimal_de("-83.543,68") == -83543.68
    assert parse_decimal_de("0,00") == 0.0


def test_parse_nominal_de_thousands_dots() -> None:
    assert parse_nominal_de("6.000") == 6000.0
    assert parse_nominal_de("63.000") == 63000.0
    assert parse_nominal_de("0") == 0.0
    assert parse_nominal_de("1.800") == 1800.0


def _extraction() -> HoldingsExtraction:
    return HoldingsExtraction(
        stichtag="15.12.2026",
        fonds="NAM Future Wealth Fund | 1982",
        positionen=[
            PositionRaw(
                isin="DK0062498333",
                bezeichnung="NOVO-NORDISK AS B DK 0,1",
                waehrung="DKK",
                nominal="6.000",
                tageskurs="278.900000",
                tageswert_fonds="223.858,73",
            ),
            PositionRaw(
                isin="US5949181045",
                bezeichnung="MICROSOFT DL-,00000625",
                waehrung="USD",
                nominal="1.600",
                tageskurs="428.190000",
                tageswert_fonds="637.899,44",
            ),
        ],
    )


def test_extraction_to_snapshot_and_changes_first_run_all_new() -> None:
    snapshot = extraction_to_snapshot(_extraction())
    assert snapshot.stichtag == "15.12.2026"
    assert snapshot.positionen["DK0062498333"].tageskurs == 278.9
    assert snapshot.positionen["US5949181045"].tageswert_fonds == 637899.44

    rows = compute_changes(snapshot, None)
    assert all(r.status == "neu" for r in rows)
    assert len(rows) == 2


def test_compute_changes_against_previous_day() -> None:
    today = extraction_to_snapshot(_extraction())
    prev = Snapshot(
        stichtag="14.12.2026",
        fonds="NAM Future Wealth Fund | 1982",
        positionen={
            "DK0062498333": extraction_to_snapshot(_extraction())
            .positionen["DK0062498333"]
            .model_copy(update={"tageskurs": 280.0, "tageswert_fonds": 230000.0}),
            "DE000OLD0000": extraction_to_snapshot(_extraction())
            .positionen["DK0062498333"]
            .model_copy(update={"isin": "DE000OLD0000", "tageskurs": 10.0}),
        },
    )
    rows = {r.isin: r for r in compute_changes(today, prev)}
    novo = rows["DK0062498333"]
    assert novo.status == "geändert"
    assert novo.delta_kurs == pytest.approx(278.9 - 280.0)
    assert novo.delta_kurs_pct is not None and novo.delta_kurs_pct < 0
    assert novo.wert_delta_eur == pytest.approx(223858.73 - 230000.0)
    assert rows["DE000OLD0000"].status == "entfernt"
    # rows with an EUR delta are sorted by absolute change descending
    with_delta = [
        r for r in compute_changes(today, prev) if r.wert_delta_eur is not None
    ]
    deltas = [abs(r.wert_delta_eur) for r in with_delta]
    assert deltas == sorted(deltas, reverse=True)


def test_report_roundtrip_snapshot_in_html() -> None:
    today = extraction_to_snapshot(_extraction())
    rows = compute_changes(today, None)
    md = render_report_md(today, None, rows)
    assert "NOVO-NORDISK" in md and "15.12.2026" in md
    html = render_report_html(today, None, rows, today.model_dump_json())
    restored = snapshot_from_report_html(html)
    assert restored is not None
    assert restored.stichtag == today.stichtag
    assert restored.positionen["US5949181045"].tageskurs == 428.19
    assert json.loads(today.model_dump_json())["stichtag"] == "15.12.2026"


def test_snapshot_from_report_html_without_marker() -> None:
    assert snapshot_from_report_html("<p>kein snapshot</p>") is None
