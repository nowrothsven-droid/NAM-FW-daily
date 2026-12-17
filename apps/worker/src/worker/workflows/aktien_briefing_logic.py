"""Pure logic for the daily stock briefing: stock list, RSS news filtering,
rendering. No I/O and no SDK imports so unit tests stay light.
"""

from __future__ import annotations

import html
import xml.etree.ElementTree as ET
from pydantic import BaseModel

NEWS_RSS_URL = "https://www.finanznachrichten.de/rss-nachrichten-medien-dpa-afx"


class Stock(BaseModel):
    name: str
    isin: str
    symbol: str  # primary Finnhub ticker, e.g. MSFT, SU.PA, SMT.L
    symbol_candidates: list[str]  # tried in order until a quote is found
    quote_currency: str
    keywords: list[str]  # lowercase substrings matched against news titles


STOCKS: list[Stock] = [
    Stock(
        name="Novo Nordisk",
        isin="DK0062498333",
        symbol="NOVO",
        symbol_candidates=["NOVO", "NOVO-B.CO", "NVO"],
        quote_currency="USD",
        keywords=["novo", "nordisk"],
    ),
    Stock(
        name="Schneider Electric",
        isin="FR0000121972",
        symbol="SU.PA",
        symbol_candidates=["SU.PA"],
        quote_currency="EUR",
        keywords=["schneider"],
    ),
    Stock(
        name="Scottish Mortgage",
        isin="GB00BLDYK618",
        symbol="SMT.L",
        symbol_candidates=["SMT.L"],
        quote_currency="GBX",
        keywords=["scottish mortgage", "smt"],
    ),
    Stock(
        name="Alibaba",
        isin="KYG017191142",
        symbol="BABA",
        symbol_candidates=["BABA"],
        quote_currency="USD",
        keywords=["alibaba"],
    ),
    Stock(
        name="Alphabet",
        isin="US02079K3059",
        symbol="GOOGL",
        symbol_candidates=["GOOGL", "GOOG"],
        quote_currency="USD",
        keywords=["alphabet", "google"],
    ),
    Stock(
        name="Microsoft",
        isin="US5949181045",
        symbol="MSFT",
        symbol_candidates=["MSFT"],
        quote_currency="USD",
        keywords=["microsoft"],
    ),
]


class Quote(BaseModel):
    name: str
    isin: str
    symbol: str
    quote_currency: str
    current: float
    change: float
    change_pct: float
    prev_close: float
    available: bool = True


class NewsItem(BaseModel):
    title: str
    link: str
    published: str
    matched_stock: str


def parse_rss_items(xml_text: str) -> list[tuple[str, str, str]]:
    """Return (title, link, published) for every <item> in an RSS 2.0 feed."""
    root = ET.fromstring(xml_text)
    items: list[tuple[str, str, str]] = []
    for item in root.iter("item"):
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        published = (item.findtext("pubDate") or "").strip()
        if title:
            items.append((title, link, published))
    return items


def match_news(
    items: list[tuple[str, str, str]], max_per_stock: int = 3
) -> list[NewsItem]:
    """Keep news whose title mentions a stock, at most max_per_stock per stock."""
    matched: list[NewsItem] = []
    for stock in STOCKS:
        hits = [
            NewsItem(
                title=title, link=link, published=published, matched_stock=stock.name
            )
            for title, link, published in items
            if any(k in title.lower() for k in stock.keywords)
        ]
        matched.extend(hits[:max_per_stock])
    return matched


def fallback_news(items: list[tuple[str, str, str]], count: int = 5) -> list[NewsItem]:
    """Latest general market headlines when no per-stock news matched."""
    return [
        NewsItem(title=title, link=link, published=published, matched_stock="Markt")
        for title, link, published in items[:count]
    ]


def render_briefing_md(quotes: list[Quote], news: list[NewsItem], as_of: str) -> str:
    lines = [
        "# Aktien-Briefing NAM FW",
        f"Stand: {as_of}",
        "",
        "| Aktie | ISIN | Symbol | Kurs | Vortag | Δ | Δ % |",
        "|---|---|---|---|---|---|---|",
    ]
    for q in quotes:
        if q.available:
            lines.append(
                f"| {q.name} | {q.isin} | {q.symbol} | {q.current:,.2f} {q.quote_currency} "
                f"| {q.prev_close:,.2f} | {q.change:+,.2f} | {q.change_pct:+.2f} % |"
            )
        else:
            lines.append(
                f"| {q.name} | {q.isin} | {q.symbol} | – kein Kurs – | – | – | – |"
            )
    lines += ["", "## News"]
    if not news:
        lines.append("– keine passenden News gefunden –")
    for n in news:
        lines.append(f"- [{n.title}]({n.link}) ({n.matched_stock}, {n.published})")
    return "\n".join(lines)


def render_briefing_html(quotes: list[Quote], news: list[NewsItem], as_of: str) -> str:
    rows = "".join(
        "<tr>"
        f"<td>{html.escape(q.name)}</td><td>{html.escape(q.isin)}</td><td>{html.escape(q.symbol)}</td>"
        + (
            f"<td>{q.current:,.2f} {html.escape(q.quote_currency)}</td><td>{q.prev_close:,.2f}</td>"
            f"<td>{q.change:+,.2f}</td><td>{q.change_pct:+.2f} %</td>"
            if q.available
            else "<td colspan='4'>kein Kurs verfügbar</td>"
        )
        + "</tr>"
        for q in quotes
    )
    news_items = (
        "".join(
            f"<li><a href='{html.escape(n.link)}'>{html.escape(n.title)}</a> "
            f"<small>({html.escape(n.matched_stock)}, {html.escape(n.published)})</small></li>"
            for n in news
        )
        or "<li>keine passenden News gefunden</li>"
    )
    return (
        f"<h2>Aktien-Briefing NAM FW</h2><p>Stand: {html.escape(as_of)}</p>"
        "<table border='1' cellpadding='4' cellspacing='0'>"
        "<tr><th>Aktie</th><th>ISIN</th><th>Symbol</th><th>Kurs</th><th>Vortag</th><th>Δ</th><th>Δ %</th></tr>"
        f"{rows}</table><h3>News</h3><ul>{news_items}</ul>"
    )
