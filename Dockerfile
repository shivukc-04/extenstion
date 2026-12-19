FROM pytorch/pytorch:2.2.2-cuda12.1-cudnn8-runtime

ENV DEBIAN_FRONTEND=noninteractive \
    HOST=0.0.0.0 \
    PORT=8000 \
    DB_PATH=/app/data/segments.db \
    STEMS_DIR=/app/data/stems \
    DOWNLOADS_DIR=/app/data/downloads

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg libsndfile1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN sed -E '/^(torch|torchvision|torchaudio)==/d' requirements.txt > /tmp/requirements.docker.txt \
    && python -m pip install --no-cache-dir -r /tmp/requirements.docker.txt

COPY run_server.py ./
COPY backend ./backend

RUN mkdir -p /app/data/stems /app/data/downloads

EXPOSE 8000

CMD ["python", "run_server.py"]
