# NAM-FW-daily

jeden Tag ein Kursupdate

## Aktuelle Kurse NAM FW

Workflow `aktuelle-kurse-nam-fw` (Deployment `aktuelle-kurse-nam-fw`), täglich 16:00 Uhr (Europe/Berlin):

1. Holt die neueste E-Mail mit "Vermögensaufstellung"-PDF aus dem Outlook-Postfach (Microsoft Graph, App-Credentials aus Workspace-Secrets).
2. Extrahiert per OCR + strukturiertem Modell-Call alle Wertpapier-Positionen (ISIN, Tageskurs, Tageswert in EUR).
3. Vergleicht den Tageskurs pro ISIN mit dem Vortags-Snapshot (JSON-Block in der zuletzt gesendeten Report-Mail).
4. Sendet eine HTML-Report-Mail mit der täglichen Preisveränderung pro Wertpapier.

Secrets (Workspace-Secrets in Mistral Studio): `OUTLOOK_TENANT_ID`, `OUTLOOK_CLIENT_ID`, `OUTLOOK_CLIENT_SECRET`, `REPORT_MAILBOX`, `REPORT_RECIPIENT`.

Lokale Tests: `cd apps/worker && uv run --all-packages --with pytest python -m pytest tests/test_aktuelle_kurse_logic.py`
