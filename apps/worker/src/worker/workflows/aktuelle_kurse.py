"""Aktuelle Kurse NAM FW: daily securities report.

Every day at 16:00 (Europe/Berlin) a scheduled run fetches the latest
"Vermögensaufstellung" PDF from the Outlook mailbox, extracts each security's
Tageskurs, compares it with the previous day's snapshot (stored as a JSON
block inside the previous report email in Sent Items), and sends an HTML
report email with the daily price change per ISIN.

All network I/O and model calls live in activities; the workflow body only
calls activities and the pure functions from ``aktuelle_kurse_logic``.
"""

from __future__ import annotations

import base64
from datetime import timedelta

import mistralai.workflows as workflows
from pydantic import BaseModel, Field

from worker.workflows.aktuelle_kurse_logic import (
    HoldingsExtraction,
    Snapshot,
    compute_changes,
    extraction_to_snapshot,
    render_report_html,
    render_report_md,
    snapshot_from_report_html,
)
from worker.workflows.mail_graph import (
    graph_request,
    graph_token,
    required_env,
    send_mail,
)

WORKFLOW_NAME = "aktuelle-kurse-nam-fw"
REPORT_SUBJECT_PREFIX = "Aktuelle Kurse NAM FW"


class DailyReportInput(BaseModel):
    dry_run: bool = Field(
        default=False,
        description="Fetch and compute, but do not send the report email.",
    )


class DailyReportOutput(BaseModel):
    stichtag: str
    fonds: str
    anzahl_positionen: int
    report_markdown: str
    email_gesendet: bool
    dry_run: bool
    bereits_verarbeitet: bool


@workflows.activity(
    start_to_close_timeout=timedelta(minutes=5), retry_policy_max_attempts=3
)
async def fetch_latest_vermogensaufstellung_pdf() -> dict:
    """Return the newest inbox message with a PDF attachment as base64."""
    token = await graph_token()
    mailbox = required_env("REPORT_MAILBOX")
    resp = await graph_request(
        "GET",
        f"/users/{mailbox}/messages",
        token,
        params={
            "$filter": "hasAttachments eq true",
            "$orderby": "receivedDateTime desc",
            "$top": "10",
            "$select": "id,subject,receivedDateTime",
        },
    )
    if resp.status_code != 200:
        raise workflows.WorkflowError(f"graph_list_messages_failed:{resp.status_code}")
    for message in resp.json().get("value", []):
        att_resp = await graph_request(
            "GET", f"/users/{mailbox}/messages/{message['id']}/attachments", token
        )
        if att_resp.status_code != 200:
            continue
        for att in att_resp.json().get("value", []):
            name = att.get("name", "")
            if att.get("contentType") == "application/pdf" or name.lower().endswith(
                ".pdf"
            ):
                return {
                    "message_id": message["id"],
                    "subject": message.get("subject", ""),
                    "received": message.get("receivedDateTime", ""),
                    "filename": name,
                    "pdf_b64": att["contentBytes"],
                }
    raise workflows.WorkflowError("keine_pdf_in_den_letzten_mails", non_retryable=True)


@workflows.activity(
    start_to_close_timeout=timedelta(minutes=10), retry_policy_max_attempts=2
)
async def extract_holdings(pdf_b64: str, filename: str) -> HoldingsExtraction:
    """OCR the PDF and extract the Wertpapier rows into a fixed schema."""
    from mistralai.client.models import DocumentURLChunk
    from mistralai.workflows.plugins.mistralai import (
        ChatCompletionRequest,
        OCRRequest,
        UserMessage,
        chat_parse_to_model,
        get_mistral_client,
        mistralai_ocr,
    )

    client = get_mistral_client()
    upload = await client.files.upload(
        file={"file_name": filename, "content": base64.b64decode(pdf_b64)},
        purpose="ocr",
    )
    signed = await client.files.get_signed_url(file_id=upload.id)
    ocr = await mistralai_ocr(
        OCRRequest(
            model="mistral-ocr-latest",
            document=DocumentURLChunk(document_url=signed.url),
        )
    )
    pages_md = "\n\n".join(page.markdown for page in ocr.pages)

    prompt = (
        "Du erhältst den OCR-Text einer 'Vermögensaufstellung' (PDF, mehrere Seiten, Markdown-Tabellen).\n"
        "Extrahiere ALLE Wertpapier-Positionen (Abschnitte Aktien und Investmentfonds), also nur Zeilen, "
        "die eine ISIN haben. Bankguthaben, Forderungen, Verbindlichkeiten, Anteilscheinklassen und "
        "Devisenkurse NICHT aufnehmen.\n"
        "Gib pro Position exakt die gedruckten Roh-Strings zurück: isin, bezeichnung, waehrung (z. B. EUR, "
        "USD, DKK), nominal (Nominal/Stücke, z. B. '6.000'), tageskurs (in der Positionswährung, z. B. "
        "'278.900000' oder '142,65') und tageswert_fonds (Tageswert in Fondswährung EUR, z. B. '223.858,73'). "
        "Zahlen NICHT umrechnen, genau so übernehmen wie gedruckt (deutsches Format: Punkt als Tausender, "
        "Komma als Dezimalstelle).\n"
        "stichtag ist das Datum in der Überschrift (z. B. '15.12.2026'), fonds der Fondsname.\n\n"
        f"OCR-Text:\n{pages_md}"
    )
    request = ChatCompletionRequest(
        model="mistral-large-latest",
        messages=[UserMessage(content=prompt)],
    )
    return await chat_parse_to_model(HoldingsExtraction, request)


@workflows.activity(
    start_to_close_timeout=timedelta(minutes=5), retry_policy_max_attempts=3
)
async def fetch_latest_snapshot() -> Snapshot | None:
    """Read the snapshot JSON embedded in the newest report email in Sent Items."""
    token = await graph_token()
    mailbox = required_env("REPORT_MAILBOX")
    resp = await graph_request(
        "GET",
        f"/users/{mailbox}/mailFolders/sentitems/messages",
        token,
        params={
            "$filter": f"contains(subject, '{REPORT_SUBJECT_PREFIX}')",
            "$orderby": "sentDateTime desc",
            "$top": "1",
            "$select": "id",
        },
    )
    if resp.status_code != 200:
        raise workflows.WorkflowError(f"graph_list_sent_failed:{resp.status_code}")
    messages = resp.json().get("value", [])
    if not messages:
        return None
    detail = await graph_request(
        "GET",
        f"/users/{mailbox}/messages/{messages[0]['id']}",
        token,
        params={"$select": "body"},
    )
    if detail.status_code != 200:
        return None
    body = detail.json().get("body", {})
    if body.get("contentType", "").lower() != "html":
        return None
    return snapshot_from_report_html(body.get("content", ""))


@workflows.workflow.define(name=WORKFLOW_NAME)
class AktuelleKurseNamFwWorkflow:
    @workflows.workflow.entrypoint
    async def run(self, inp: DailyReportInput) -> DailyReportOutput:
        mail = await fetch_latest_vermogensaufstellung_pdf()
        extraction = await extract_holdings(mail["pdf_b64"], mail["filename"])
        snapshot = extraction_to_snapshot(extraction)
        prev = await fetch_latest_snapshot()

        already = prev is not None and prev.stichtag == snapshot.stichtag
        rows = compute_changes(snapshot, prev)
        report_md = render_report_md(snapshot, prev, rows)
        subject = f"{REPORT_SUBJECT_PREFIX} – {snapshot.stichtag}"

        email_sent = False
        if not inp.dry_run and not already:
            report_html = render_report_html(
                snapshot, prev, rows, snapshot.model_dump_json()
            )
            await send_mail(subject, report_html, required_env("REPORT_RECIPIENT"))
            email_sent = True

        return DailyReportOutput(
            stichtag=snapshot.stichtag,
            fonds=snapshot.fonds,
            anzahl_positionen=len(snapshot.positionen),
            report_markdown=report_md,
            email_gesendet=email_sent,
            dry_run=inp.dry_run,
            bereits_verarbeitet=already,
        )
