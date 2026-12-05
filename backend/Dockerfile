FROM python:3.13-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

RUN groupadd --system --gid 10001 cloudfusion \
    && useradd --system --uid 10001 --gid cloudfusion --no-create-home cloudfusion

COPY app ./app
COPY alembic ./alembic
COPY alembic.ini .

USER cloudfusion
EXPOSE 8000

CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
