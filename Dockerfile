# The app only. Ollama runs in its own container, see compose.yaml.
FROM python:3.14-slim

WORKDIR /app
COPY requirements.txt pyproject.toml ./
RUN pip install --no-cache-dir -r requirements.txt
COPY src ./src
COPY data ./data
# Editable, because the data folder is found relative to the source.
RUN pip install --no-cache-dir --no-deps -e . \
    && useradd --create-home app \
    && mkdir var && python -c "from superstore_agent.warehouse import build; build()" \
    && chown -R app var

USER app
ENV SUPERSTORE_HOST=0.0.0.0
EXPOSE 8000
CMD ["superstore-web"]
