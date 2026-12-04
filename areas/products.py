"""Canonical product catalogue for the Institutional Market Report.

One place defines every instrument the daily calculations need: the equity
indices, the cross-asset block (commodities, FX), the two sector universes and
the volume proxies used for breadth-style volume comparisons. Collectors, the
evidence packet and the tests all read this module, so a symbol is added or
retired once, not in five scripts.

Groups
------
indices, extra_indices, commodities, fx, us_sectors, eu_sectors
    Priced instruments. Every one must carry a bar dated exactly on the Report
    Date or the edition fails closed.

Baseline rule
-------------
Xetra-listed names (``.DE``) take the previous year's 30 December close as the
YTD baseline; every other market uses 31 December. ``edition.year_end_baseline``
resolves the actual trading day inside the series.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Product:
    symbol: str
    name: str
    group: str
    currency: str
    unit: str | None = None
    baseline: str = 'calendar'  # 'calendar' -> 31/12, 'xetra' -> 30/12
    required: bool = True
    note: str = ''


def _p(symbol, name, group, currency, **kw):
    return Product(symbol, name, group, currency, **kw)


INDICES = [
    _p('^GSPC', 'S&P 500', 'indices', 'USD', unit='index points'),
    _p('^IXIC', 'NASDAQ Composite', 'indices', 'USD', unit='index points'),
    _p('^DJI', 'Dow Jones Industrial Average', 'indices', 'USD', unit='index points'),
    _p('^GDAXI', 'DAX', 'indices', 'EUR', unit='index points', baseline='xetra'),
    _p('^FCHI', 'CAC 40', 'indices', 'EUR', unit='index points'),
    _p('^FTSE', 'FTSE 100', 'indices', 'GBP', unit='index points'),
]

EXTRA_INDICES = [
    _p('^STOXX50E', 'Euro STOXX 50', 'extra_indices', 'EUR', unit='index points'),
]

COMMODITIES = [
    _p('BZ=F', 'Brent Crude (front month)', 'commodities', 'USD', unit='USD/bbl'),
    _p('CL=F', 'WTI Crude (front month)', 'commodities', 'USD', unit='USD/bbl'),
    _p('GC=F', 'Gold (front month)', 'commodities', 'USD', unit='USD/oz'),
    _p('SI=F', 'Silver (front month)', 'commodities', 'USD', unit='USD/oz'),
]

FX = [
    _p('EURUSD=X', 'EUR/USD', 'fx', 'USD', unit='USD per EUR'),
    _p('JPY=X', 'USD/JPY', 'fx', 'JPY', unit='JPY per USD'),
    _p('DX-Y.NYB', 'US Dollar Index (DXY)', 'fx', 'USD', unit='index points'),
]

US_SECTORS = [
    _p('XLB', 'Materials', 'us_sectors', 'USD', note='SPDR sector ETF, price return'),
    _p('XLC', 'Communication Services', 'us_sectors', 'USD', note='SPDR sector ETF, price return'),
    _p('XLE', 'Energy', 'us_sectors', 'USD', note='SPDR sector ETF, price return'),
    _p('XLF', 'Financials', 'us_sectors', 'USD', note='SPDR sector ETF, price return'),
    _p('XLI', 'Industrials', 'us_sectors', 'USD', note='SPDR sector ETF, price return'),
    _p('XLK', 'Technology', 'us_sectors', 'USD', note='SPDR sector ETF, price return'),
    _p('XLP', 'Consumer Staples', 'us_sectors', 'USD', note='SPDR sector ETF, price return'),
    _p('XLRE', 'Real Estate', 'us_sectors', 'USD', note='SPDR sector ETF, price return'),
    _p('XLU', 'Utilities', 'us_sectors', 'USD', note='SPDR sector ETF, price return'),
    _p('XLV', 'Health Care', 'us_sectors', 'USD', note='SPDR sector ETF, price return'),
    _p('XLY', 'Consumer Discretionary', 'us_sectors', 'USD', note='SPDR sector ETF, price return'),
]

EU_SECTORS = [
    _p('EXV3.DE', 'Technology', 'eu_sectors', 'EUR', baseline='xetra',
       note='iShares STOXX Europe 600 sector UCITS ETF (Xetra)'),
    _p('EXV1.DE', 'Banks', 'eu_sectors', 'EUR', baseline='xetra',
       note='iShares STOXX Europe 600 sector UCITS ETF (Xetra)'),
    _p('EXH5.DE', 'Insurance', 'eu_sectors', 'EUR', baseline='xetra',
       note='iShares STOXX Europe 600 sector UCITS ETF (Xetra)'),
    _p('EXH4.DE', 'Industrials', 'eu_sectors', 'EUR', baseline='xetra',
       note='iShares STOXX Europe 600 sector UCITS ETF (Xetra)'),
    _p('EXV4.DE', 'Health Care', 'eu_sectors', 'EUR', baseline='xetra',
       note='iShares STOXX Europe 600 sector UCITS ETF (Xetra)'),
    _p('EXH9.DE', 'Utilities', 'eu_sectors', 'EUR', baseline='xetra',
       note='iShares STOXX Europe 600 sector UCITS ETF (Xetra)'),
    _p('EXH1.DE', 'Energy', 'eu_sectors', 'EUR', baseline='xetra',
       note='iShares STOXX Europe 600 sector UCITS ETF (Xetra)'),
    _p('EXV6.DE', 'Basic Resources', 'eu_sectors', 'EUR', baseline='xetra',
       note='iShares STOXX Europe 600 sector UCITS ETF (Xetra)'),
    _p('EXH8.DE', 'Retail', 'eu_sectors', 'EUR', baseline='xetra',
       note='iShares STOXX Europe 600 sector UCITS ETF (Xetra)'),
    _p('EXV9.DE', 'Travel & Leisure', 'eu_sectors', 'EUR', baseline='xetra',
       note='iShares STOXX Europe 600 sector UCITS ETF (Xetra)'),
]

GROUPS: dict[str, list[Product]] = {
    'indices': INDICES,
    'extra_indices': EXTRA_INDICES,
    'commodities': COMMODITIES,
    'fx': FX,
    'us_sectors': US_SECTORS,
    'eu_sectors': EU_SECTORS,
}

PRODUCTS: dict[str, Product] = {p.symbol: p for group in GROUPS.values() for p in group}

# Every priced product must produce a bar on the Report Date.
REQUIRED: list[str] = [s for s, p in PRODUCTS.items() if p.required]

# Yahoo exposes consolidated venue volume on the composite indices: the S&P 500
# series carries NYSE consolidated share volume and the Nasdaq Composite carries
# the Nasdaq total. Both reproduce the exchange tallies to within rounding.
VOLUME_PROXIES = {'NYSE': '^GSPC', 'NASDAQ': '^IXIC'}

# FRED series used where the official series exists. The Treasury CSV stays
# authoritative for the curve; FRED supplies the credit spreads that only ICE
# BofA publishes.
FRED_SERIES = {
    'DGS3MO': 'US Treasury 3M par yield (%)',
    'DGS2': 'US Treasury 2Y par yield (%)',
    'DGS5': 'US Treasury 5Y par yield (%)',
    'DGS10': 'US Treasury 10Y par yield (%)',
    'DGS30': 'US Treasury 30Y par yield (%)',
    'BAMLC0A0CM': 'ICE BofA US Corporate OAS (%)',
    'BAMLH0A0HYM2': 'ICE BofA US High Yield OAS (%)',
    'BAMLHE00EHYIOAS': 'ICE BofA Euro High Yield OAS (%)',
}

TREASURY_TENORS = ('3M', '2Y', '5Y', '10Y', '30Y')


def group_of(symbol: str) -> str:
    return PRODUCTS[symbol].group


def symbols(*groups: str) -> list[str]:
    """Symbols for the named groups, in catalogue order (all groups if none)."""
    names = groups or tuple(GROUPS)
    return [p.symbol for name in names for p in GROUPS[name]]
