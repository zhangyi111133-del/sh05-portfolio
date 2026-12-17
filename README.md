# SH-05 Portfolio Monitoring and Rebalancing System

Brunel University London, EE3657-D final-year project. This repository is the English
build of the system; a Chinese build exists separately and does not live here.

## What it does

A single-user Streamlit application that watches a US-equity watchlist:

- **Home** – navigation and system status.
- **Snapshot** – live quote table for every holding (last, change, weight, market value).
- **Trend** – daily candles, MA20/MA60, RSI, support and resistance.
- **Fundamentals** – KPIs for each ticker, with trend flags versus the previous snapshot.
- **Change** – highlights what moved since the last refresh, plus optional AI reading.
- **Advisor** – LLM assistant for portfolio questions (template portfolio, holdings
  walkthrough, rebalance explanation, free chat).
- **Library** – profile cards for the tickers in the library.
- **Manage** – portfolios, holdings, cash, trades, CSV import, export.

## Run locally

```bash
pip install -r requirements.txt
streamlit run app_en.py
```

## Data sources

Public sources only, each with a fallback chain: daily candles (four-level fallback),
fundamentals (SEC company facts plus Eastmoney), valuation percentile (statistical page,
then a quote endpoint, then a local computation). No credentials are stored in this
repository; the SEC user-agent string only contains a contact placeholder.

## AI configuration

The assistant reads its key from the environment, and falls back to Streamlit secrets
when deployed on Streamlit Community Cloud:

| Name | Required | Meaning |
| --- | --- | --- |
| `ARK_API_KEY` | yes | Volcengine Ark API key |
| `ARK_MODEL` | no | model name, defaults to `deepseek-v4-1-flash-260910` |
| `ARK_BASE_URL` | no | endpoint, defaults to the Ark OpenAI-compatible base URL |

Without a key the app still runs; only the AI panels report "not configured".

## Deployment

Streamlit Community Cloud: main file `app_en.py`, dependencies from `requirements.txt`,
the API key pasted into the app's Secrets panel. A `Dockerfile` is included for any
container platform.
