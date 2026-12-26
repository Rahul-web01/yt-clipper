FROM python:3.12-slim
# fonts for captions/hooks, Node.js for yt-dlp's YouTube JS challenges (ffmpeg comes from imageio-ffmpeg)
RUN apt-get update && apt-get install -y --no-install-recommends fonts-dejavu-core nodejs \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY clipper.py upload.py ./
COPY ytclipper ytclipper
COPY campaigns campaigns
# OmniRoute runs on the host: docker run --network host --env-file .env -v "$PWD/output:/app/output" -v "$PWD/work:/app/work" yt-clipper "<url>"
ENTRYPOINT ["python", "clipper.py"]
