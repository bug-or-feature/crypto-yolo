FROM python:3.14-slim AS build
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
COPY pyproject.toml uv.lock README.md ./
COPY yolo ./yolo
RUN uv sync --frozen --extra sheets --no-editable
# object-store drivers for a DATA_DIR such as s3://bucket/yolo or gs://bucket/yolo
ARG EXTRA_PACKAGES=""
RUN if [ -n "$EXTRA_PACKAGES" ]; then uv pip install --python .venv/bin/python $EXTRA_PACKAGES; fi

FROM python:3.14-slim
RUN useradd --create-home --uid 10001 yolo
COPY --from=build /app/.venv /app/.venv
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1
RUN mkdir /data && chown yolo /data
USER yolo
WORKDIR /home/yolo
ENTRYPOINT ["yolo"]
CMD ["run"]
