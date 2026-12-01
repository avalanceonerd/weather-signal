FROM python:3.13-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
RUN mkdir -p /data && chown 65532:65532 /data
COPY server.py .
USER 65532:65532
ENTRYPOINT ["python","server.py"]
