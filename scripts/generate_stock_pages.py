"""Generate the static stock score pages.

    BACKEND_URL=https://... python3 scripts/generate_stock_pages.py MU NVDA   # fetch or update these
    BACKEND_URL=https://... python3 scripts/generate_stock_pages.py --all     # refresh every stock
    python3 scripts/generate_stock_pages.py                                   # rebuild only, no fetching

Writes stock/<ticker>/index.html for each stock, the list at stock/index.html
and the /stock/ entries in sitemap.xml, all from data/stock_scores.json.

Scores come from the existing /stock-score endpoint. Only the company name,
ticker, rounded scores and date are kept: this repo and the pages are public,
so explanations, decimals, prices and the backend address stay out. A stock's
saved scores are only replaced when a complete new set came back.
"""
import colorsys
import html
import json
import math
import os
import re
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from string import Template

import requests

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data" / "stock_scores.json"
SITE = "https://www.stockscore.co.uk"
VALID_TICKER = re.compile(r"^[A-Z0-9]{1,6}([.-][A-Z]{1,3})?$")

# Same order and names as the app's scorecard
CATEGORIES = [
    ("market_performance", "Market Performance", "Price trend, trading volume and volatility."),
    ("valuation_ratios", "Valuation Ratios", "How the share price compares with the company's earnings, sales and assets."),
    ("profitability", "Profitability", "How much of its revenue and capital the company turns into profit."),
    ("growth_metrics", "Growth Metrics", "How quickly revenue and earnings are growing."),
    ("recommendations", "Recommendations", "How analysts have rated the stock over the last few months."),
    ("liquidity_and_solvency", "Liquidity & Solvency", "Ability to cover short-term bills and long-term debt."),
    ("price_targets", "Price Targets", "How analyst price targets compare with the current price."),
    ("ownership_and_sentiment", "Ownership & Sentiment", "Insider and institutional ownership, short interest and overall risk."),
    ("forecast_and_trends", "Forecast & Trends", "Where earnings estimates are heading, and how past results compared with them."),
]

# Everyday names, where trimming the legal name reads badly
NAMES = {
    "AMZN": "Amazon", "ASML": "ASML", "BA": "Boeing", "DIS": "Walt Disney", "KO": "Coca-Cola",
    "LLY": "Eli Lilly", "NKE": "Nike", "NVO": "Novo Nordisk", "QCOM": "Qualcomm", "TSM": "TSMC",
    "XOM": "ExxonMobil",
}


def whole(score):
    """Round halves up, as the app does (Python's round() gives 8.5 -> 8)."""
    return math.floor(score + 0.5)


def gradient(score):
    """The app's scoreColor() and _shinyGradientFor(), given the rounded score so
    that equal numbers always get the same colour."""
    base = (0xEF, 0x53, 0x50) if score < 4 else (0xFF, 0xCA, 0x28) if score <= 6 else (0x66, 0xBB, 0x6A)
    h, l, s = colorsys.rgb_to_hls(*(c / 255 for c in base))

    def shade(delta):
        rgb = colorsys.hls_to_rgb(h, min(max(l + delta, 0), 1), s)
        return "#" + "".join(f"{round(c * 255):02x}" for c in rgb)

    return f"linear-gradient(135deg, {shade(0.25)} 0%, {shade(0)} 40%, {shade(-0.18)} 90%)"


def short_name(name):
    return re.sub(r",?\s+(Inc\.?|Incorporated|Corporation|Corp\.?|Company|Co\.|Ltd\.?|plc|Public Limited Company)$", "", name, flags=re.I)


def fetch(backend, ticker):
    response = requests.get(f"{backend}/stock-score", params={"symbol": ticker}, timeout=60)
    response.raise_for_status()
    data = response.json()
    if "error" in data:
        raise ValueError(data["error"])
    scores = {}
    for key, label, _ in CATEGORIES:
        score = (data["details"].get(key) or {}).get("score")
        if score is None:
            raise ValueError(f"no {label} score")
        # The backend shows exactly 5.0 for a category it has no data for
        if score == 5.0:
            raise ValueError(f"{label} looks like a no-data placeholder (5.0)")
        scores[key] = score
    if not data.get("company_name") or data["company_name"] == "-":
        raise ValueError("no company name")
    return {
        "company": data["company_name"],
        "date": f"{datetime.now(timezone.utc):%Y-%m-%d}",
        "overall": whole(data["total_score"]),
        "scores": {key: whole(score) for key, score in scores.items()},
    }


def display_name(ticker, stock):
    return NAMES.get(ticker) or short_name(stock["company"])


def long_date(iso):
    day = date.fromisoformat(iso)
    return f"{day.day} {day:%B %Y}"


def logo_html(ticker):
    if (ROOT / "logos" / f"{ticker}.png").exists():
        return f'<img class="logo" src="/logos/{ticker}.png" alt="" width="64" height="64" loading="lazy" />'
    return f'<span class="logo logo-text" aria-hidden="true">{html.escape(ticker[:2])}</span>'


def template(name):
    return Template((Path(__file__).parent / name).read_text())


def render_stock(ticker, stock):
    e = html.escape
    name, overall, updated = display_name(ticker, stock), stock["overall"], long_date(stock["date"])
    tiles = "\n".join(
        f'        <li class="tile" style="background:{gradient(stock["scores"][key])}">'
        f'<span class="tile-name">{e(label)}</span><span class="tile-score">{stock["scores"][key]}</span></li>'
        for key, label, _ in CATEGORIES)
    meanings = "\n".join(
        f"        <div><dt>{e(label)}</dt><dd>{e(text)}</dd></div>" for _, label, text in CATEGORIES)
    return template("stock_page_template.html").substitute(
        nav=template("stock_nav_template.html").template,
        footer=template("stock_footer_template.html").substitute(year=stock["date"][:4]),
        title=e(f"{name} ({ticker}) Stock Score: {overall}/10"),
        description=e(f"{name} ({ticker}) scores {overall}/10 on Stock Score. See its scores for valuation, "
                      f"profitability, growth and six more categories. Updated {updated}."),
        url=f"{SITE}/stock/{ticker.lower()}/",
        ticker=e(ticker), name=e(name), company=e(stock["company"]), logo=logo_html(ticker),
        tiles=tiles, meanings=meanings, overall=overall, overall_bg=gradient(overall),
        summary=e(f"{name} ({ticker}) has an overall Stock Score of {overall} out of 10."),
        iso_date=stock["date"], date=updated)


def render_list(stocks):
    e = html.escape
    rows = "\n".join(
        f'      <li><a href="/stock/{t.lower()}/">{logo_html(t)}'
        f'<span class="name">{e(display_name(t, s))}<small>{e(t)}</small></span></a></li>'
        for t, s in sorted(stocks.items(), key=lambda item: display_name(*item).lower()))
    latest = max(s["date"] for s in stocks.values())
    return template("stock_list_template.html").substitute(
        nav=template("stock_nav_template.html").template,
        footer=template("stock_footer_template.html").substitute(year=latest[:4]),
        rows=rows, count=len(stocks), url=f"{SITE}/stock/",
        iso_date=latest, date=long_date(latest))


def update_sitemap(stocks):
    path = ROOT / "sitemap.xml"
    kept = re.sub(r"  <url>\s*<loc>[^<]*/stock/[^<]*</loc>.*?</url>\n", "", path.read_text(), flags=re.S)
    pages = [("", max(s["date"] for s in stocks.values()))]
    pages += [(f"{t.lower()}/", s["date"]) for t, s in sorted(stocks.items())]
    entries = "".join(
        f"  <url>\n    <loc>{SITE}/stock/{page}</loc>\n    <lastmod>{day}</lastmod>\n  </url>\n" for page, day in pages)
    path.write_text(kept.replace("</urlset>", entries + "</urlset>"))


def main():
    stocks = json.loads(DATA.read_text()) if DATA.exists() else {}
    tickers = sorted(stocks) if sys.argv[1:] == ["--all"] else [t.strip().upper() for t in sys.argv[1:]]
    backend = os.environ.get("BACKEND_URL", "").rstrip("/")
    if tickers and not backend:
        sys.exit("Set BACKEND_URL to fetch scores.")
    failed = []
    for ticker in tickers:
        try:
            if not VALID_TICKER.match(ticker):
                raise ValueError("not a valid ticker")
            stocks[ticker] = fetch(backend, ticker)
            print(f"{ticker}: {stocks[ticker]['overall']}/10")
        except requests.RequestException as err:
            # Not printing err: it contains the backend address
            failed.append(ticker)
            print(f"{ticker}: skipped, request failed ({type(err).__name__})")
        except (ValueError, KeyError) as err:
            failed.append(ticker)
            print(f"{ticker}: skipped, {err}")
    if not stocks:
        sys.exit("No scores to build pages from.")

    DATA.write_text(json.dumps(dict(sorted(stocks.items())), indent=1, ensure_ascii=False) + "\n")
    for ticker, stock in stocks.items():
        out = ROOT / "stock" / ticker.lower() / "index.html"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(render_stock(ticker, stock))
    (ROOT / "stock" / "index.html").write_text(render_list(stocks))
    update_sitemap(stocks)
    print(f"Built {len(stocks)} stock pages, the list and the sitemap")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
