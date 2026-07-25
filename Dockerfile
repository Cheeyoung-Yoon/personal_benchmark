FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/src

WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir .

COPY schemas ./schemas
COPY docs ./docs
COPY tests ./tests

CMD ["python", "-m", "unittest", "discover", "-s", "tests", "-v"]
