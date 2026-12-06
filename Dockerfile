FROM python:3.12-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/src:/app \
    VOICEGUARD_DB_PATH=/app/data/voiceguard.db

COPY requirements.txt pyproject.toml policies.json ./
RUN pip install --no-cache-dir -r requirements.txt

COPY src ./src
COPY scripts ./scripts
COPY .streamlit ./.streamlit
COPY app_ui.py ./app_ui.py
COPY tests ./tests

RUN mkdir -p /app/data

EXPOSE 8000 8501

CMD ["uvicorn", "voiceguard.api:app", "--host", "0.0.0.0", "--port", "8000"]
