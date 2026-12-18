FROM node:22-bookworm-slim AS frontend
WORKDIR /build
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/index.html frontend/tsconfig.json frontend/vite.config.ts ./
COPY frontend/src ./src
RUN npm run build

FROM python:3.12-slim AS service
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    MEMORA_PROFILE=service \
    MEMORA_LOAD_DOTENV=0 \
    MEMORA_WEB_DIST=/app/web
WORKDIR /app
COPY backend/requirements.txt backend/requirements-postgres.txt ./backend/
RUN pip install --no-cache-dir -r backend/requirements-postgres.txt \
    && useradd --system --uid 10001 memora
COPY alembic.ini ./
COPY backend/app ./backend/app
COPY backend/migrations ./backend/migrations
COPY backend/provision_geniffy_worker.py ./backend/
COPY --from=frontend /build/dist ./web
USER 10001
EXPOSE 8000
CMD ["sh", "-c", ": \"${MEMORA_WEB_DIST:?Set the hosted frontend build directory}\" \"${DATABASE_URL:?Set the hosted PostgreSQL connection}\"; export MEMORA_LOAD_DOTENV=0; exec uvicorn backend.app.main:app --host 0.0.0.0 --port \"${PORT:-8000}\" --no-access-log"]
