ARG VKI_BASE_IMAGE=python:3.13-slim
FROM ${VKI_BASE_IMAGE}
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY backend/ /app/
COPY chrome-extension/ /opt/local-kb/chrome-extension/
ENV VKI_EXTENSION_DIR=/opt/local-kb/chrome-extension
USER 1000:1000
ENTRYPOINT ["python", "-m", "vki"]
