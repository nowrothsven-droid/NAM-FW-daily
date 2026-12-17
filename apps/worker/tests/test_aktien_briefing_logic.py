"""Unit tests for the stock briefing logic."""

from worker.workflows.aktien_briefing_logic import (
    STOCKS,
    Quote,
    match_news,
    parse_rss_items,
    render_briefing_html,
    render_briefing_md,
)

RSS_SAMPLE = """<?xml version="1.0" encoding="utf-8"?>
<rss version="2.0"><channel><title>Test</title>
<item><title>Microsoft experiencias Gewinnsprung</title><link>https://example.com/1</link><pubDate>Mon, 15 Dec 2026 09:00:00 +0100</pubDate></item>
<item><title>Novo Nordisk senkt Prognose</title><link>https://example.com/2</link><pubDate>Mon, 15 Dec 2026 08:00:00 +0100</pubDate></item>
<item><title>DAX steigt</title><link>https://example.com/3</link><pubDate>Mon, 15 Dec 2026 07:00:00 +0100</pubDate></item>
</channel></rss>
"""


def test_parse_rss_items() -> None:
    items = parse_rss_items(RSS_SAMPLE)
    assert len(items) == 3
    assert items[0][0].startswith("Microsoft")


def test_match_news_filters_by_stock_keywords() -> None:
    news = match_news(parse_rss_items(RSS_SAMPLE))
    stocks = {n.matched_stock for n in news}
    assert stocks == {"Microsoft", "Novo Nordisk"}
    assert all("DAX" not in n.title for n in news)


def test_render_briefing_contains_quotes_and_news() -> None:
    quotes = [
        Quote(
            name=s.name,
            isin=s.isin,
            symbol=s.symbol,
            quote_currency=s.quote_currency,
            current=100.0,
            change=-1.5,
            change_pct=-1.48,
            prev_close=101.5,
        )
        for s in STOCKS
    ]
    news = match_news(parse_rss_items(RSS_SAMPLE))
    md = render_briefing_md(quotes, news, "15.12.2026 10:00 UTC")
    assert "Aktien-Briefing NAM FW" in md
    assert "MSFT" in md and "-1,48" in md.replace(".", ",", 0) or "-1.48" in md
    assert "Novo Nordisk senkt Prognose" in md
    html_out = render_briefing_html(quotes, news, "15.12.2026 10:00 UTC")
    assert "<table" in html_out and "example.com/2" in html_out


def test_six_stocks_configured() -> None:
    assert len(STOCKS) == 6
    assert {s.symbol for s in STOCKS} == {
        "NOVO",
        "SU.PA",
        "SMT.L",
        "BABA",
        "GOOGL",
        "MSFT",
    }
