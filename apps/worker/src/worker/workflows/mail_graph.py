"""Shared Microsoft Graph helpers for the mail-based workflows.

Plain async helpers (no activity decorators): each workflow module wraps the
calls it needs in its own decorated activities. All I/O stays inside
activities; secrets are read from the worker environment.
"""

from __future__ import annotations

import os

import mistralai.workflows as workflows

GRAPH_BASE = "https://graph.microsoft.com/v1.0"
LOGIN_BASE = "https://login.microsoftonline.com"


def required_env(name: str) -> str:
    value = os.environ.get(name, "")
    if not value:
        raise workflows.WorkflowError(
            f"secret_not_configured:{name}", non_retryable=True
        )
    return value


async def graph_token() -> str:
    import httpx

    tenant = required_env("OUTLOOK_TENANT_ID")
    client_id = required_env("OUTLOOK_CLIENT_ID")
    client_secret = required_env("OUTLOOK_CLIENT_SECRET")
    async with httpx.AsyncClient(timeout=30) as http:
        resp = await http.post(
            f"{LOGIN_BASE}/{tenant}/oauth2/v2.0/token",
            data={
                "grant_type": "client_credentials",
                "client_id": client_id,
                "client_secret": client_secret,
                "scope": "https://graph.microsoft.com/.default",
            },
        )
    if resp.status_code != 200:
        raise workflows.WorkflowError(
            f"graph_token_failed:{resp.status_code}", non_retryable=True
        )
    return resp.json()["access_token"]


async def graph_request(
    method: str,
    path: str,
    token: str,
    params: dict | None = None,
    json_body: dict | None = None,
):
    import httpx

    async with httpx.AsyncClient(
        timeout=60, headers={"Authorization": f"Bearer {token}"}
    ) as http:
        return await http.request(
            method, f"{GRAPH_BASE}{path}", params=params, json=json_body
        )


async def send_mail(subject: str, html_body: str, recipient: str) -> None:
    token = await graph_token()
    mailbox = required_env("REPORT_MAILBOX")
    resp = await graph_request(
        "POST",
        f"/users/{mailbox}/sendMail",
        token,
        json_body={
            "message": {
                "subject": subject,
                "body": {"contentType": "HTML", "content": html_body},
                "toRecipients": [{"emailAddress": {"address": recipient}}],
            }
        },
    )
    if resp.status_code not in (202, 200):
        raise workflows.WorkflowError(f"graph_send_failed:{resp.status_code}")
