FROM python:3.12-slim
WORKDIR /opt/omnimind
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 OMNIMIND_HOME=/data
COPY pyproject.toml LICENSE README.md ./
COPY src/ src/
RUN python -m pip install --no-cache-dir . && mkdir -p /data && chown 10001:10001 /data
USER 10001:10001
VOLUME ["/data"]
EXPOSE 8765
CMD ["omnimind", "serve", "--host", "0.0.0.0"]
