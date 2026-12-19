"""Deterministic, offline market data for demo copies (MARKET_DATA_SOURCE=synthetic).

A throwaway preview must not call Yahoo, FRED or SEC EDGAR, yet the cash optimizer, screener and charts still need
numbers. `services.market_data` routes here when synthetic mode is on. Every value is derived from the symbol alone
(a CRC32-seeded random walk), so the same symbol always gets the same series and nothing touches the network.
None of it is real market data.
"""

import os
import zlib

import numpy as np

NOTE = "Synthetic demo market data: no live prices, FRED or SEC data in this copy"
PERIOD_DAYS = {"5d": 5, "1mo": 21, "3mo": 63, "6mo": 126, "1y": 252, "2y": 504, "5y": 1260, "10y": 2520, "max": 2520}
# Level-like series (yields in percent, the VIX, FX rates, $1 money funds) move little and sit near a fixed level.
LEVELS = {"^IRX": 4.2, "^TNX": 4.3, "^VIX": 16.0, "SPAXX": 1.0, "FDRXX": 1.0, "SPRXX": 1.0, "VMFXX": 1.0}
ANCHORS = {"SPY": 600.0}
ETFS = {"SPY", "VOO", "VTI", "QQQ", "VGT", "SMH", "XLK", "XLV", "XLI", "XLE", "XLF", "XLY", "XLP", "XLU"}
SECTORS = ["Technology", "Healthcare", "Industrials", "Energy", "Financial Services", "Consumer Cyclical", "Consumer Defensive", "Utilities"]
LOOKTHROUGH = ["AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "META", "AVGO", "JPM", "LLY", "XOM"]


def enabled() -> bool:
    return os.getenv("MARKET_DATA_SOURCE", "").strip().lower() == "synthetic"


def _rng(symbol: str, salt: str = "") -> np.random.Generator:
    return np.random.default_rng(zlib.crc32(f"{salt}:{symbol.upper()}".encode()))


def closes(symbol: str, period: str = "2y") -> list[float]:
    """Daily closes, oldest first, ending at the symbol's anchor price."""
    n = PERIOD_DAYS.get(period, 504)
    sym = symbol.upper()
    rng = _rng(sym, "px")
    if sym in LEVELS or sym.endswith("USD=X"):
        level = LEVELS.get(sym, 0.5 + rng.random())  # FX: USD per unit, somewhere in 0.5-1.5
        if level == 1.0 and sym not in ("^IRX", "^TNX", "^VIX"):
            return [1.0] * n
        noise = rng.normal(0, 0.01, n).cumsum() * (0.05 if sym.endswith("USD=X") else 1)
        return [round(float(level * (1 + x - noise[-1])), 4) for x in noise]
    end = ANCHORS.get(sym) or float(20 + rng.random() * 380)
    rets = rng.normal(0.08 / 252, 0.18 / np.sqrt(252), n)
    path = np.exp(np.cumsum(rets))
    return [round(float(p), 2) for p in end * path / path[-1]]


def fundamentals(symbol: str) -> dict:
    sym = symbol.upper()
    rng = _rng(sym, "fund")
    etf = sym in ETFS
    price = closes(sym, "5d")[-1]
    shares = float(rng.integers(200, 20000)) * 1e6
    margin_prev = float(rng.uniform(0.05, 0.35))
    margin_now = margin_prev + float(rng.uniform(-0.04, 0.05))
    rev_growth = float(rng.uniform(-0.05, 0.30))
    pe = float(rng.uniform(12, 38))
    return {
        "symbol": sym,
        "name": f"{sym} (demo)",
        "sector": None if etf else SECTORS[int(rng.integers(len(SECTORS)))],
        "industry": None if etf else "Demo industry",
        "country": "United States",
        "market_cap": price * shares,
        "revenue_growth": rev_growth,
        "operating_margin": margin_now,
        "margin_now": margin_now,
        "margin_prev": margin_prev,
        "debt_to_equity": float(rng.uniform(0.1, 1.8)),
        "free_cash_flow": price * shares / pe * float(rng.uniform(0.5, 1.1)),
        "trailing_pe": pe,
        "forward_pe": pe * float(rng.uniform(0.8, 1.0)),
        "beta": float(rng.uniform(0.6, 1.6)),
        "price": price,
        "shares_outstanding": shares,
        "quote_type": "ETF" if etf else "EQUITY",
        "summary": f"Synthetic demo company for {sym}. Figures are generated, not reported.",
        "website": None,
        "employees": None if etf else int(rng.integers(500, 200000)),
        "dividend_yield": float(rng.uniform(0, 0.03)),
        "price_to_sales": float(rng.uniform(1, 12)),
        "peg": float(rng.uniform(0.8, 3.0)),
        "roe": float(rng.uniform(0.05, 0.40)),
        "gross_margin": margin_now + float(rng.uniform(0.1, 0.3)),
        "profit_margin": margin_now * 0.8,
        "current_ratio": float(rng.uniform(0.8, 3.0)),
        "target_price": price * float(rng.uniform(0.9, 1.25)),
        "analyst_rating": ["buy", "hold", "strong_buy"][int(rng.integers(3))],
        "short_pct_float": float(rng.uniform(0.005, 0.06)),
    }


def etf_holdings(symbol: str) -> dict[str, float]:
    """Top-holding weights (fractions) for a fund; deterministic per fund."""
    rng = _rng(symbol, "etf")
    picks = rng.choice(LOOKTHROUGH, size=6, replace=False)
    w = np.sort(rng.uniform(0.02, 0.08, 6))[::-1]
    return {str(s): round(float(x), 4) for s, x in zip(picks, w, strict=True)}


def fund_lookthrough(symbol: str) -> dict:
    rng = _rng(symbol, "lt")
    sectors = rng.dirichlet(np.ones(len(SECTORS)))
    bonds = float(rng.uniform(0, 0.1))
    return {
        "top_holdings": etf_holdings(symbol),
        "sectors": {s.lower().replace(" ", "_"): round(float(x), 4) for s, x in zip(SECTORS, sectors, strict=True)},
        "asset_mix": {"Stocks": round(0.98 - bonds, 4), "Bonds": round(bonds, 4), "Cash": 0.02},
    }


def edgar_filing_context(ticker: str) -> dict:
    return {
        "citation": {"form": "10-K", "filing_date": None, "accession": None, "url": None},
        "risk_factors": f"{NOTE}. No filing for {ticker.upper()} was read.",
        "mdna": "",
        "financials": "",
    }
