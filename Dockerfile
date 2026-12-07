# API + pipeline. Secrets come from .env at run time (docker compose env_file), never baked in.
FROM python:3.12-slim

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY desk ./desk

EXPOSE 8000
CMD ["uvicorn", "desk.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
