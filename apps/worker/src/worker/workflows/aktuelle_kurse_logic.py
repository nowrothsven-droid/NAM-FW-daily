"""Pure, deterministic logic for the daily securities report.

No I/O and no SDK imports here: the workflow body and the unit tests share
these functions. All parsing handles the German number format used in the
"Vermögensaufstellung" PDFs (thousands '.', decimal ',').
"""

from __future__ import annotations

import html
from pydantic import BaseModel, Field


class Position(BaseModel):
    isin: str
    bezeichnung: str
    waehrung: str
    nominal: float
    tageskurs: float
    tageswert_fonds: float


class PositionRaw(BaseModel):
    """One Wertpapier row as printed in the PDF, numbers as raw strings."""

    isin: str
    bezeichnung: str
    waehrung: str
    nominal: str = Field(description="Nominal/Stücke as printed, e.g. '6.000'")
    tageskurs: str = Field(
        description="Tageskurs as printed in the position currency, e.g. '278.900000' or '142,65'"
    )
    tageswert_fonds: str = Field(
        description="Tageswert in Fondswährung (EUR) as printed, e.g. '223.858,73'"
    )


class HoldingsExtraction(BaseModel):
    """Structured output schema for the PDF extraction model call."""

    stichtag: str = Field(description="Stichtag of the report, e.g. '15.12.2026'")
    fonds: str = Field(description="Name of the fund, e.g. 'NAM Future Wealth Fund'")
    positionen: list[PositionRaw]


class Snapshot(BaseModel):
    stichtag: str
    fonds: str
    positionen: dict[str, Position]


class ChangeRow(BaseModel):
    isin: str
    bezeichnung: str
    waehrung: str
    kurs_heute: float | None
    kurs_vortag: float | None
    delta_kurs: float | None
    delta_kurs_pct: float | None
    wert_delta_eur: float | None
    status: str  # neu | entfernt | unverändert | geändert


def parse_decimal_de(value: str) -> float:
    """Parse a German-formatted decimal number.

    "1.234.567,89" -> 1234567.89; "142,65" -> 142.65; "278.900000" -> 278.9.
    Rule: if a comma is present, dots are thousands separators; otherwise the
    dot is the decimal separator (quotes in this PDF use 6 decimal places).
    """
    cleaned = value.strip().replace("EUR", "").replace(" ", "")
    if not cleaned:
        raise ValueError("empty number")
    if "," in cleaned:
        cleaned = cleaned.replace(".", "").replace(",", ".")
    return float(cleaned)


def parse_nominal_de(value: str) -> float:
    """Parse Nominal/Stücke: integer quantities, dots are thousands separators."""
    cleaned = value.strip().replace(".", "").replace(",", ".")
    return float(cleaned) if cleaned else 0.0


def extraction_to_snapshot(extraction: HoldingsExtraction) -> Snapshot:
    positionen: dict[str, Position] = {}
    for raw in extraction.positionen:
        isin = raw.isin.strip().upper()
        if not isin:
            continue
        positionen[isin] = Position(
            isin=isin,
            bezeichnung=raw.bezeichnung.strip(),
            waehrung=raw.waehrung.strip().upper(),
            nominal=parse_nominal_de(raw.nominal),
            tageskurs=parse_decimal_de(raw.tageskurs),
            tageswert_fonds=parse_decimal_de(raw.tageswert_fonds),
        )
    return Snapshot(
        stichtag=extraction.stichtag.strip(),
        fonds=extraction.fonds.strip(),
        positionen=positionen,
    )


def compute_changes(today: Snapshot, prev: Snapshot | None) -> list[ChangeRow]:
    prev_pos = prev.positionen if prev else {}
    rows: list[ChangeRow] = []
    for isin, pos in today.positionen.items():
        old = prev_pos.get(isin)
        if old is None:
            rows.append(
                ChangeRow(
                    isin=isin,
                    bezeichnung=pos.bezeichnung,
                    waehrung=pos.waehrung,
                    kurs_heute=pos.tageskurs,
                    kurs_vortag=None,
                    delta_kurs=None,
                    delta_kurs_pct=None,
                    wert_delta_eur=None,
                    status="neu",
                )
            )
            continue
        delta_kurs = pos.tageskurs - old.tageskurs
        delta_pct = (delta_kurs / old.tageskurs * 100) if old.tageskurs else None
        wert_delta = pos.tageswert_fonds - old.tageswert_fonds
        status = "unverändert" if delta_kurs == 0 and wert_delta == 0 else "geändert"
        rows.append(
            ChangeRow(
                isin=isin,
                bezeichnung=pos.bezeichnung,
                waehrung=pos.waehrung,
                kurs_heute=pos.tageskurs,
                kurs_vortag=old.tageskurs,
                delta_kurs=delta_kurs,
                delta_kurs_pct=delta_pct,
                wert_delta_eur=wert_delta,
                status=status,
            )
        )
    for isin, old in prev_pos.items():
        if isin not in today.positionen:
            rows.append(
                ChangeRow(
                    isin=isin,
                    bezeichnung=old.bezeichnung,
                    waehrung=old.waehrung,
                    kurs_heute=None,
                    kurs_vortag=old.tageskurs,
                    delta_kurs=None,
                    delta_kurs_pct=None,
                    wert_delta_eur=None,
                    status="entfernt",
                )
            )
    rows.sort(
        key=lambda r: abs(r.wert_delta_eur)
        if r.wert_delta_eur is not None
        else float("inf"),
        reverse=True,
    )
    return rows


def _fmt_de(value: float | None, digits: int = 2) -> str:
    if value is None:
        return "–"
    return f"{value:,.{digits}f}".replace(",", "X").replace(".", ",").replace("X", ".")


def render_report_md(
    today: Snapshot, prev: Snapshot | None, rows: list[ChangeRow]
) -> str:
    prev_date = prev.stichtag if prev else "–"
    lines = [
        f"# Aktuelle Kurse – {today.fonds}",
        f"Stichtag: **{today.stichtag}** (Vortag: {prev_date})",
        "",
        "| Wertpapier | ISIN | Währ. | Kurs heute | Kurs Vortag | Δ Kurs | Δ % | Δ Wert (EUR) | Status |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        lines.append(
            f"| {r.bezeichnung} | {r.isin} | {r.waehrung} | {_fmt_de(r.kurs_heute)} | {_fmt_de(r.kurs_vortag)} "
            f"| {_fmt_de(r.delta_kurs)} | {_fmt_de(r.delta_kurs_pct)} | {_fmt_de(r.wert_delta_eur)} | {r.status} |"
        )
    total = sum(p.tageswert_fonds for p in today.positionen.values())
    lines += ["", f"Wertpapiervermögen gesamt: **{_fmt_de(total)} EUR**"]
    return "\n".join(lines)


def render_report_html(
    today: Snapshot, prev: Snapshot | None, rows: list[ChangeRow], snapshot_json: str
) -> str:
    prev_date = html.escape(prev.stichtag) if prev else "–"
    body_rows = []
    for r in rows:
        body_rows.append(
            "<tr>"
            f"<td>{html.escape(r.bezeichnung)}</td><td>{html.escape(r.isin)}</td><td>{html.escape(r.waehrung)}</td>"
            f"<td>{_fmt_de(r.kurs_heute)}</td><td>{_fmt_de(r.kurs_vortag)}</td>"
            f"<td>{_fmt_de(r.delta_kurs)}</td><td>{_fmt_de(r.delta_kurs_pct)}</td><td>{_fmt_de(r.wert_delta_eur)}</td>"
            f"<td>{html.escape(r.status)}</td></tr>"
        )
    total = sum(p.tageswert_fonds for p in today.positionen.values())
    return (
        f"<h2>Aktuelle Kurse – {html.escape(today.fonds)}</h2>"
        f"<p>Stichtag: <b>{html.escape(today.stichtag)}</b> (Vortag: {prev_date})</p>"
        "<table border='1' cellpadding='4' cellspacing='0'>"
        "<tr><th>Wertpapier</th><th>ISIN</th><th>Währ.</th><th>Kurs heute</th><th>Kurs Vortag</th>"
        "<th>Δ Kurs</th><th>Δ %</th><th>Δ Wert (EUR)</th><th>Status</th></tr>"
        + "".join(body_rows)
        + f"</table><p>Wertpapiervermögen gesamt: <b>{_fmt_de(total)} EUR</b></p>"
        f"<!--SNAPSHOT:{html.escape(snapshot_json)}-->"
    )


def snapshot_from_report_html(body_html: str) -> Snapshot | None:
    marker = "<!--SNAPSHOT:"
    start = body_html.find(marker)
    if start == -1:
        return None
    start += len(marker)
    end = body_html.find("-->", start)
    if end == -1:
        return None
    import json

    return Snapshot.model_validate(json.loads(html.unescape(body_html[start:end])))
