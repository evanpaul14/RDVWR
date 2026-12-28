FROM python:3.15-slim

# ffmpeg is needed by /api/download/reddit-video to merge video + audio
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY *.py VERSION ./
COPY core/ core/
COPY parsing/ parsing/
COPY reddit/ reddit/
COPY gql/ gql/
COPY routes/ routes/
COPY static/ static/
COPY templates/ templates/

# Unpack the language detector's model now (core/langmodel.py) instead of on every
# container's first start.
RUN python -c "from core import langmodel; langmodel.load()"

# Shown by /healthz; set by the build (see docker-compose.yml), since the image has no .git.
ARG APP_BUILD=""
ARG APP_COMMIT=""
ENV APP_BUILD=$APP_BUILD APP_COMMIT=$APP_COMMIT
ENV PYTHONUNBUFFERED=1
# Reddit login cookies live here; mount a volume on /data to keep them across rebuilds.
ENV REDDIT_LOGIN_FILE=/data/.reddit_login.json
RUN mkdir -p /data
EXPOSE 8002

# WEB_CONCURRENCY defaults to 1 worker (threads handle concurrency within it). Each
# worker keeps its own OAuth device pool and, without REDIS_URL set, its own
# in-process cache/rate-limit state — so raising this past 1 only makes sense once
# REDIS_URL points at a shared Redis instance (see helpers.py).
ENV WEB_CONCURRENCY=1
# Threads: a video streamed to a slow client holds one for the whole transfer.
# Keep-alive: gunicorn's 2s default makes a player reconnect for nearly every segment, which is
# slow over a high-latency link; idle connections don't hold a thread.
CMD ["sh", "-c", "exec gunicorn --bind 0.0.0.0:8002 --workers ${WEB_CONCURRENCY} --threads 32 --keep-alive 75 --timeout 200 app:app"]
