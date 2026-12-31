FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends fonts-noto-cjk \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /opt/omnimind
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 OMNIMIND_HOME=/data
COPY pyproject.toml LICENSE README.md ./
COPY src/ src/
RUN python -m pip install --no-cache-dir . && mkdir -p /data && chown 10001:10001 /data
USER 10001:10001
VOLUME ["/data"]
EXPOSE 8765
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD ["python", "-c", "import http.client,sys; c=http.client.HTTPConnection('127.0.0.1',8765,timeout=3); c.request('GET','/healthz'); sys.exit(c.getresponse().status != 204)"]
CMD ["omnimind", "serve", "--host", "0.0.0.0"]
