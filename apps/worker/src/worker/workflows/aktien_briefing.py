"""Aktien-Briefing NAM FW: daily 10:00 stock briefing email.

Scheduled run (Europe/Berlin 10:00) that fetches current quotes for the six
Aktien of the NAM FW portfolio from Finnhub (API key from the workspace
secret ``finnhub_api_key``), matches current German market news from an RSS
feed, and sends an HTML briefing to the configured recipient. All I/O lives
in activities; rendering and matching are pure functions.
"""

from __future__ import annotations

from datetime import UTC, timedelta

import mistralai.workflows as workflows
from pydantic import BaseModel, Field

from worker.workflows.aktien_briefing_logic import (
    NEWS_RSS_URL,
    STOCKS,
    NewsItem,
    Quote,
    fallback_news,
    match_news,
    parse_rss_items,
    render_briefing_html,
    render_briefing_md,
)
from worker.workflows.mail_graph import required_env, send_mail

WORKFLOW_NAME = "aktien-briefing-nam-fw"
BRIEFING_RECIPIENT = "sven.nowroth@hnvest.com"
FINNHUB_BASE = "https://finnhub.io/api/v1"


class BriefingInput(BaseModel):
    dry_run: bool = Field(
        default=False, description="Compute the briefing but do not send the email."
    )


class BriefingOutput(BaseModel):
    as_of: str
    quotes: list[Quote]
    news: list[NewsItem]
    briefing_markdown: str
    email_gesendet: bool
    dry_run: bool


@workflows.activity(
    start_to_close_timeout=timedelta(minutes=5), retry_policy_max_attempts=3
)
async def finnhub_quote(symbol_candidates: list[str]) -> dict | None:
    """Current quote for the first candidate ticker that returns one.

    Response fields: c=current, d=change, dp=change %, pc=prev close.
    Returns None when no candidate has a quote (e.g. symbol not covered).
    """
    import httpx

    token = required_env("FINNHUB_API_KEY")
    async with httpx.AsyncClient(timeout=30) as http:
        for symbol in symbol_candidates:
            resp = await http.get(
                f"{FINNHUB_BASE}/quote", params={"symbol": symbol, "token": token}
            )
            if resp.status_code in (401, 429):
                raise workflows.WorkflowError(
                    f"finnhub_quote_failed:{symbol}:{resp.status_code}"
                )
            if resp.status_code != 200:
                continue  # e.g. 403: exchange not covered by the plan, try next symbol
            data = resp.json()
            if data and data.get("c") not in (None, 0):
                return data
    return None


@workflows.activity(
    start_to_close_timeout=timedelta(minutes=5), retry_policy_max_attempts=3
)
async def fetch_market_news() -> list[tuple[str, str, str]]:
    """Fetch the RSS market-news feed and return (title, link, published) items."""
    import httpx

    async with httpx.AsyncClient(timeout=30) as http:
        resp = await http.get(NEWS_RSS_URL)
    if resp.status_code != 200:
        raise workflows.WorkflowError(f"news_rss_failed:{resp.status_code}")
    return parse_rss_items(resp.text)


@workflows.workflow.define(name=WORKFLOW_NAME)
class AktienBriefingNamFwWorkflow:
    @workflows.workflow.entrypoint
    async def run(self, inp: BriefingInput) -> BriefingOutput:
        quotes: list[Quote] = []
        for stock in STOCKS:
            data = await finnhub_quote(stock.symbol_candidates)
            quotes.append(
                Quote(
                    name=stock.name,
                    isin=stock.isin,
                    symbol=stock.symbol,
                    quote_currency=stock.quote_currency,
                    current=float(data["c"]) if data else 0.0,
                    change=float(data.get("d") or 0.0) if data else 0.0,
                    change_pct=float(data.get("dp") or 0.0) if data else 0.0,
                    prev_close=float(data.get("pc") or 0.0) if data else 0.0,
                    available=data is not None,
                )
            )

        rss_items = await fetch_market_news()
        news = match_news(rss_items) or fallback_news(rss_items)
        as_of = workflows.workflow.now().astimezone(UTC).strftime("%d.%m.%Y %H:%M UTC")
        briefing_md = render_briefing_md(quotes, news, as_of)

        email_sent = False
        if not inp.dry_run:
            await send_mail(
                f"Aktien-Briefing NAM FW – {as_of}",
                render_briefing_html(quotes, news, as_of),
                BRIEFING_RECIPIENT,
            )
            email_sent = True

        return BriefingOutput(
            as_of=as_of,
            quotes=quotes,
            news=news,
            briefing_markdown=briefing_md,
            email_gesendet=email_sent,
            dry_run=inp.dry_run,
        )
