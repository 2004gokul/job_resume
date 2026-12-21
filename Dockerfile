FROM node:22-bookworm-slim AS codex-cli
RUN npm install --global @openai/codex

FROM python:3.12-slim
WORKDIR /app

# Keep the official Codex CLI in the isolated worker image; the UI never sees
# the host Codex credential directory.
COPY --from=codex-cli /usr/local/bin/node /usr/local/bin/node
COPY --from=codex-cli /usr/local/bin/codex /usr/local/bin/codex
COPY --from=codex-cli /usr/local/lib/node_modules /usr/local/lib/node_modules

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .

ENV JOB_TRACKER_DATA_DIR=/data
EXPOSE 8000
CMD ["uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
