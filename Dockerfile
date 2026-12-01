FROM python:3.13-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
RUN mkdir -p /data && chown 65532:65532 /data
COPY weather_signal/ weather_signal/
USER 65532:65532
HEALTHCHECK --interval=60s --start-period=90s CMD python -c "import os,time; assert time.time()-os.stat('/data/weather.sqlite.heartbeat').st_mtime<180"
ENTRYPOINT ["python","-m","weather_signal"]
CMD ["run"]
