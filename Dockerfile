FROM python:3.12-slim-bookworm

RUN apt-get update
RUN apt-get install -y --no-install-recommends libvips42 libimage-exiftool-perl ffmpeg

COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt

RUN useradd --system --uid 1000 --create-home pix 
RUN mkdir -p /data /external 
RUN chown pix:pix /data

ENV PYTHONPATH=/app
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV PIX_MEDIA_LOCATION=/data

WORKDIR /app
COPY static static
COPY server server

USER pix
EXPOSE 2283
CMD ["uvicorn", "server.main:app", "--host", "0.0.0.0", "--port", "2283", "--proxy-headers"]
