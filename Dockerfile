FROM node:22-alpine AS assets
WORKDIR /build
COPY package*.json ./
COPY scripts/assets.mjs scripts/
RUN npm ci --ignore-scripts && npm run assets
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 OCEAN_BIND=0.0.0.0 OCEAN_STORE=/data MPLCONFIGDIR=/tmp/ocean-mpl HOME=/tmp
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends fonts-noto-cjk && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY ocean/ ./ocean/
COPY --from=assets /build/ocean/ ./ocean/
COPY scripts/make_samples.py ./scripts/make_samples.py
RUN python scripts/make_samples.py
RUN mkdir -p /data && touch /data/.ocean-volume && chown -R 65532:65532 /data && chmod 0700 /data && chmod 0600 /data/.ocean-volume
USER 65532:65532
EXPOSE 8765
CMD ["python","-m","ocean"]
