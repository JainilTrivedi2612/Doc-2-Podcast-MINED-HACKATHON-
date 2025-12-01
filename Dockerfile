FROM ghcr.io/astral-sh/uv:0.7.8 AS uv
FROM python:3.12-slim
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
COPY src ./src
RUN uv sync --frozen --no-dev && useradd --uid 10001 --create-home app \
    && mkdir /data && chown app:app /data
USER app
WORKDIR /data
ENTRYPOINT ["/app/.venv/bin/doc2podcast"]
CMD ["--help"]
