FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir -e ".[postgres,llm]"
EXPOSE 8000
# Shell form so $PORT is read at start: Render (and most hosts) set it; 8000 everywhere else.
# exec keeps uvicorn as PID 1, so it gets the stop signal and shuts down cleanly.
CMD exec uvicorn decision_tracker.api:app --host 0.0.0.0 --port "${PORT:-8000}"
