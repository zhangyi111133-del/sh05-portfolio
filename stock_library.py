# -*- coding: utf-8 -*-
"""Curated US stock and ETF library used by the Ticker Library page.

The library only supplies short display names, asset type and sector group. It
does not restrict manual ticker entry, so any valid US ticker can still be added
from the Portfolio page.
"""

COMMON_US_STOCKS: list = [
    # Technology
    {"code": "AAPL", "name": "Apple", "type": "Stock", "group": "Technology"},
    {"code": "MSFT", "name": "Microsoft", "type": "Stock", "group": "Technology"},
    {"code": "GOOGL", "name": "Alphabet", "type": "Stock", "group": "Technology"},
    {"code": "AMZN", "name": "Amazon", "type": "Stock", "group": "Technology"},
    {"code": "NVDA", "name": "NVIDIA", "type": "Stock", "group": "Technology"},
    {"code": "META", "name": "Meta Platforms", "type": "Stock", "group": "Technology"},
    {"code": "TSLA", "name": "Tesla", "type": "Stock", "group": "Technology"},
    {"code": "NFLX", "name": "Netflix", "type": "Stock", "group": "Technology"},
    {"code": "AMD", "name": "Advanced Micro Devices", "type": "Stock", "group": "Technology"},
    {"code": "INTC", "name": "Intel", "type": "Stock", "group": "Technology"},
    {"code": "AVGO", "name": "Broadcom", "type": "Stock", "group": "Technology"},
    {"code": "ORCL", "name": "Oracle", "type": "Stock", "group": "Technology"},
    {"code": "CRM", "name": "Salesforce", "type": "Stock", "group": "Technology"},
    {"code": "QCOM", "name": "Qualcomm", "type": "Stock", "group": "Technology"},
    {"code": "TXN", "name": "Texas Instruments", "type": "Stock", "group": "Technology"},
    {"code": "MU", "name": "Micron Technology", "type": "Stock", "group": "Technology"},
    {"code": "CSCO", "name": "Cisco", "type": "Stock", "group": "Technology"},
    {"code": "IBM", "name": "IBM", "type": "Stock", "group": "Technology"},
    {"code": "DELL", "name": "Dell", "type": "Stock", "group": "Technology"},
    {"code": "SMCI", "name": "Super Micro Computer", "type": "Stock", "group": "Technology"},
    {"code": "ARM", "name": "Arm Holdings", "type": "Stock", "group": "Technology"},
    {"code": "TSM", "name": "TSMC ADR", "type": "Stock", "group": "Technology"},
    {"code": "PLTR", "name": "Palantir", "type": "Stock", "group": "Technology"},
    {"code": "SNOW", "name": "Snowflake", "type": "Stock", "group": "Technology"},
    {"code": "UBER", "name": "Uber", "type": "Stock", "group": "Technology"},
    {"code": "SHOP", "name": "Shopify", "type": "Stock", "group": "Technology"},
    {"code": "PANW", "name": "Palo Alto Networks", "type": "Stock", "group": "Technology"},
    {"code": "PYPL", "name": "PayPal", "type": "Stock", "group": "Technology"},
    # Consumer
    {"code": "WMT", "name": "Walmart", "type": "Stock", "group": "Consumer"},
    {"code": "COST", "name": "Costco", "type": "Stock", "group": "Consumer"},
    {"code": "KO", "name": "Coca-Cola", "type": "Stock", "group": "Consumer"},
    {"code": "PEP", "name": "PepsiCo", "type": "Stock", "group": "Consumer"},
    {"code": "MCD", "name": "McDonald's", "type": "Stock", "group": "Consumer"},
    {"code": "NKE", "name": "Nike", "type": "Stock", "group": "Consumer"},
    {"code": "SBUX", "name": "Starbucks", "type": "Stock", "group": "Consumer"},
    {"code": "DIS", "name": "Disney", "type": "Stock", "group": "Consumer"},
    {"code": "TGT", "name": "Target", "type": "Stock", "group": "Consumer"},
    {"code": "HD", "name": "Home Depot", "type": "Stock", "group": "Consumer"},
    {"code": "LOW", "name": "Lowe's", "type": "Stock", "group": "Consumer"},
    {"code": "LULU", "name": "Lululemon", "type": "Stock", "group": "Consumer"},
    {"code": "CMG", "name": "Chipotle", "type": "Stock", "group": "Consumer"},
    {"code": "PG", "name": "Procter & Gamble", "type": "Stock", "group": "Consumer"},
    {"code": "MAR", "name": "Marriott", "type": "Stock", "group": "Consumer"},
    # Financials
    {"code": "JPM", "name": "JPMorgan Chase", "type": "Stock", "group": "Financials"},
    {"code": "BAC", "name": "Bank of America", "type": "Stock", "group": "Financials"},
    {"code": "V", "name": "Visa", "type": "Stock", "group": "Financials"},
    {"code": "MA", "name": "Mastercard", "type": "Stock", "group": "Financials"},
    {"code": "GS", "name": "Goldman Sachs", "type": "Stock", "group": "Financials"},
    {"code": "MS", "name": "Morgan Stanley", "type": "Stock", "group": "Financials"},
    {"code": "AXP", "name": "American Express", "type": "Stock", "group": "Financials"},
    {"code": "SCHW", "name": "Charles Schwab", "type": "Stock", "group": "Financials"},
    {"code": "BLK", "name": "BlackRock", "type": "Stock", "group": "Financials"},
    {"code": "C", "name": "Citigroup", "type": "Stock", "group": "Financials"},
    {"code": "WFC", "name": "Wells Fargo", "type": "Stock", "group": "Financials"},
    # Healthcare
    {"code": "JNJ", "name": "Johnson & Johnson", "type": "Stock", "group": "Healthcare"},
    {"code": "PFE", "name": "Pfizer", "type": "Stock", "group": "Healthcare"},
    {"code": "MRK", "name": "Merck", "type": "Stock", "group": "Healthcare"},
    {"code": "LLY", "name": "Eli Lilly", "type": "Stock", "group": "Healthcare"},
    {"code": "UNH", "name": "UnitedHealth", "type": "Stock", "group": "Healthcare"},
    {"code": "ABBV", "name": "AbbVie", "type": "Stock", "group": "Healthcare"},
    {"code": "TMO", "name": "Thermo Fisher", "type": "Stock", "group": "Healthcare"},
    {"code": "MDT", "name": "Medtronic", "type": "Stock", "group": "Healthcare"},
    {"code": "BMY", "name": "Bristol Myers Squibb", "type": "Stock", "group": "Healthcare"},
    # Industrials & Energy
    {"code": "BA", "name": "Boeing", "type": "Stock", "group": "Industrials & Energy"},
    {"code": "CAT", "name": "Caterpillar", "type": "Stock", "group": "Industrials & Energy"},
    {"code": "GE", "name": "GE Aerospace", "type": "Stock", "group": "Industrials & Energy"},
    {"code": "XOM", "name": "Exxon Mobil", "type": "Stock", "group": "Industrials & Energy"},
    {"code": "CVX", "name": "Chevron", "type": "Stock", "group": "Industrials & Energy"},
    {"code": "COP", "name": "ConocoPhillips", "type": "Stock", "group": "Industrials & Energy"},
    {"code": "SLB", "name": "SLB", "type": "Stock", "group": "Industrials & Energy"},
    {"code": "HON", "name": "Honeywell", "type": "Stock", "group": "Industrials & Energy"},
    {"code": "LMT", "name": "Lockheed Martin", "type": "Stock", "group": "Industrials & Energy"},
    {"code": "RTX", "name": "RTX", "type": "Stock", "group": "Industrials & Energy"},
    {"code": "UNP", "name": "Union Pacific", "type": "Stock", "group": "Industrials & Energy"},
    {"code": "UPS", "name": "UPS", "type": "Stock", "group": "Industrials & Energy"},
    {"code": "MMM", "name": "3M", "type": "Stock", "group": "Industrials & Energy"},
    # Communication
    {"code": "VZ", "name": "Verizon", "type": "Stock", "group": "Communication"},
    {"code": "T", "name": "AT&T", "type": "Stock", "group": "Communication"},
    {"code": "CMCSA", "name": "Comcast", "type": "Stock", "group": "Communication"},
    # China ADRs
    {"code": "BABA", "name": "Alibaba", "type": "Stock", "group": "China ADRs"},
    {"code": "PDD", "name": "PDD Holdings", "type": "Stock", "group": "China ADRs"},
    {"code": "JD", "name": "JD.com", "type": "Stock", "group": "China ADRs"},
    {"code": "BIDU", "name": "Baidu", "type": "Stock", "group": "China ADRs"},
    {"code": "TME", "name": "Tencent Music", "type": "Stock", "group": "China ADRs"},
    {"code": "BILI", "name": "Bilibili", "type": "Stock", "group": "China ADRs"},
    {"code": "ZTO", "name": "ZTO Express", "type": "Stock", "group": "China ADRs"},
    {"code": "YUMC", "name": "Yum China", "type": "Stock", "group": "China ADRs"},
    {"code": "NIO", "name": "NIO", "type": "Stock", "group": "China ADRs"},
    # Crypto & Fintech
    {"code": "COIN", "name": "Coinbase", "type": "Stock", "group": "Crypto & Fintech"},
    {"code": "MSTR", "name": "MicroStrategy", "type": "Stock", "group": "Crypto & Fintech"},
    {"code": "SQ", "name": "Block", "type": "Stock", "group": "Crypto & Fintech"},
    # ETFs
    {"code": "SPY", "name": "SPDR S&P 500 ETF Trust", "type": "ETF", "group": "ETF"},
    {"code": "QQQ", "name": "Invesco QQQ Trust", "type": "ETF", "group": "ETF"},
    {"code": "VOO", "name": "Vanguard S&P 500 ETF", "type": "ETF", "group": "ETF"},
    {"code": "VTI", "name": "Vanguard Total Stock Market ETF", "type": "ETF", "group": "ETF"},
    {"code": "DIA", "name": "SPDR Dow Jones Industrial Average ETF", "type": "ETF", "group": "ETF"},
    {"code": "IWM", "name": "iShares Russell 2000 ETF", "type": "ETF", "group": "ETF"},
    {"code": "VXUS", "name": "Vanguard Total International Stock ETF", "type": "ETF", "group": "ETF"},
    {"code": "EEM", "name": "iShares MSCI Emerging Markets ETF", "type": "ETF", "group": "ETF"},
    {"code": "XLK", "name": "Technology Select Sector SPDR", "type": "ETF", "group": "ETF"},
    {"code": "XLE", "name": "Energy Select Sector SPDR", "type": "ETF", "group": "ETF"},
    {"code": "XLV", "name": "Health Care Select Sector SPDR", "type": "ETF", "group": "ETF"},
    {"code": "XLF", "name": "Financial Select Sector SPDR", "type": "ETF", "group": "ETF"},
    {"code": "XLY", "name": "Consumer Discretionary Select Sector SPDR", "type": "ETF", "group": "ETF"},
    {"code": "XLP", "name": "Consumer Staples Select Sector SPDR", "type": "ETF", "group": "ETF"},
    {"code": "SMH", "name": "VanEck Semiconductor ETF", "type": "ETF", "group": "ETF"},
    {"code": "GLD", "name": "SPDR Gold Shares", "type": "ETF", "group": "ETF"},
    {"code": "SLV", "name": "iShares Silver Trust", "type": "ETF", "group": "ETF"},
    {"code": "USO", "name": "United States Oil Fund", "type": "ETF", "group": "ETF"},
    {"code": "TLT", "name": "iShares 20+ Year Treasury Bond ETF", "type": "ETF", "group": "ETF"},
    {"code": "IEF", "name": "iShares 7-10 Year Treasury Bond ETF", "type": "ETF", "group": "ETF"},
    {"code": "SHY", "name": "iShares 1-3 Year Treasury Bond ETF", "type": "ETF", "group": "ETF"},
    {"code": "LQD", "name": "iShares iBoxx $ Investment Grade Corporate Bond ETF", "type": "ETF", "group": "ETF"},
    {"code": "HYG", "name": "iShares iBoxx $ High Yield Corporate Bond ETF", "type": "ETF", "group": "ETF"},
    {"code": "VNQ", "name": "Vanguard Real Estate ETF", "type": "ETF", "group": "ETF"},
    {"code": "ARKK", "name": "ARK Innovation ETF", "type": "ETF", "group": "ETF"},
    {"code": "XLU", "name": "Utilities Select Sector SPDR", "type": "ETF", "group": "ETF"},
]


def search_stocks(keyword: str = "", stock_type: str = "All") -> list:
    """Filter the library by ticker, name or group, and by asset type."""
    kw = (keyword or "").strip().lower()
    result = []
    for s in COMMON_US_STOCKS:
        if stock_type != "All" and s["type"] != stock_type:
            continue
        if kw and kw not in s["code"].lower() and kw not in s["name"].lower() \
                and kw not in s["group"].lower():
            continue
        result.append(s)
    return result


def get_stock_name(code: str) -> str:
    """Return the English display name for a ticker; unknown tickers fall back to the code."""
    code = (code or "").strip().upper()
    for s in COMMON_US_STOCKS:
        if s["code"] == code:
            return s["name"]
    return code
