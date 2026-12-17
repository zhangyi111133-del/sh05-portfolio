# Deployment image for the SH-05 portfolio monitor (English build).
# Streamlit serves on 7860 because that is the port Hugging Face Spaces expects.
FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    STREAMLIT_SERVER_HEADLESS=true \
    STREAMLIT_BROWSER_GATHER_USAGE_STATS=false

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Cache, log and config folders are written at runtime; make them explicit so the
# first request does not depend on a mkdir race.
RUN mkdir -p kline_cache fin_cache logs advice_history portfolio_configs/_trades portfolio_configs/_versions

EXPOSE 7860

CMD ["streamlit", "run", "app_en.py", \
     "--server.port", "7860", \
     "--server.address", "0.0.0.0", \
     "--server.headless", "true", \
     "--browser.gatherUsageStats", "false"]
