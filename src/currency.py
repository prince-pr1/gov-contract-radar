"""Multi-currency formatting, UK GBp pence normalization, FX-to-USD conversion, and region helpers."""

from __future__ import annotations

EU_TICKER_SUFFIXES = (
    ".DE",  # Germany (XETRA)
    ".F",   # Germany (Frankfurt)
    ".PA",  # France (Euronext Paris)
    ".L",   # UK (London)
    ".MI",  # Italy (Borsa Italiana)
    ".AS",  # Netherlands (Euronext Amsterdam)
    ".BR",  # Belgium (Euronext Brussels)
    ".ST",  # Sweden (Nasdaq Stockholm)
    ".OL",  # Norway (Oslo Bors)
    ".CO",  # Denmark (Nasdaq Copenhagen)
    ".HE",  # Finland (Nasdaq Helsinki)
    ".MC",  # Spain (Bolsa de Madrid)
    ".SW",  # Switzerland (SIX)
    ".WA",  # Poland (Warsaw)
    ".LS",  # Portugal (Euronext Lisbon)
    ".VI",  # Austria (Vienna)
    ".IR",  # Ireland (Euronext Dublin)
)

CURRENCY_SYMBOLS: dict[str, str] = {
    "USD": "$",
    "EUR": "€",
    "GBP": "£",
    "CHF": "CHF ",
    "SEK": "SEK ",
    "NOK": "NOK ",
    "DKK": "DKK ",
    "PLN": "PLN ",
    "CAD": "C$",
}

# Reference FX rates to USD for consistent market-cap & contract-to-mcap screening
APPROX_FX_TO_USD: dict[str, float] = {
    "USD": 1.00,
    "EUR": 1.08,
    "GBP": 1.27,
    "CHF": 1.13,
    "SEK": 0.095,
    "NOK": 0.092,
    "DKK": 0.145,
    "PLN": 0.25,
    "CZK": 0.043,
    "HUF": 0.0027,
    "RON": 0.22,
    "BGN": 0.55,
    "CAD": 0.72,
}


def detect_region_from_ticker(ticker: str) -> str:
    """Returns 'EU' for European-exchange Yahoo tickers, otherwise 'US'."""
    sym = ticker.upper().strip()
    return "EU" if sym.endswith(EU_TICKER_SUFFIXES) else "US"


def normalize_currency_and_price(
    raw_currency: str | None,
    price: float | None,
) -> tuple[str, float | None, float]:
    """Handles London Stock Exchange GBp/GBX pence quotes.

    Returns (normalized_currency_code, normalized_price, divisor).
    """
    code = (raw_currency or "USD").strip()
    if code in {"GBp", "GBX", "ILA"}:
        divisor = 100.0
        norm_code = "GBP" if code in {"GBp", "GBX"} else "ILS"
        return norm_code, (price / divisor if price is not None else None), divisor
    return code.upper(), price, 1.0


def currency_symbol(currency: str | None) -> str:
    return CURRENCY_SYMBOLS.get((currency or "USD").upper(), f"{(currency or 'USD').upper()} ")


def to_usd(amount: float, currency: str | None) -> float:
    code = (currency or "USD").upper().strip()
    rate = APPROX_FX_TO_USD.get(code, 1.0)
    return amount * rate


def format_price(price: float, currency: str | None = "USD") -> str:
    return f"{currency_symbol(currency)}{price:.2f}"


def format_millions(amount: float, currency: str | None = "USD", decimals: int = 1) -> str:
    return f"{currency_symbol(currency)}{amount / 1_000_000:.{decimals}f}M"
