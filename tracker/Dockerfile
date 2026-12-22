FROM ghcr.io/astral-sh/uv:python3.13-bookworm-slim
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev
COPY tracker tracker
ENV DATA_DIR=/data
VOLUME /data
EXPOSE 8000
# One worker only: the alert loop and the request budget live in this process.
CMD ["uv", "run", "--no-sync", "uvicorn", "tracker.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
