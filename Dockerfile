ARG VKI_BASE_IMAGE=python:3.13-slim
FROM ${VKI_BASE_IMAGE} AS semantic-assets
ARG VKI_REQUIRE_BUILD_CA=0
RUN --mount=type=secret,id=build_ca_bundle \
    if [ -s /run/secrets/build_ca_bundle ]; then \
        export PIP_CERT=/run/secrets/build_ca_bundle; \
        echo "Using the supplied build CA bundle (PIP_CERT)."; \
    elif [ "$VKI_REQUIRE_BUILD_CA" = 1 ]; then \
        echo "Build CA bundle is missing or empty. Check VKI_BUILD_CA_BUNDLE." >&2; \
        exit 1; \
    fi && \
    python -m pip install --no-cache-dir --target /opt/embedding-runtime \
    numpy==2.3.5 onnxruntime==1.23.2 tokenizers==0.22.2
RUN --mount=type=secret,id=build_ca_bundle \
    if [ -s /run/secrets/build_ca_bundle ]; then \
        export SSL_CERT_FILE=/run/secrets/build_ca_bundle; \
        echo "Using the supplied build CA bundle (SSL_CERT_FILE)."; \
    elif [ "$VKI_REQUIRE_BUILD_CA" = 1 ]; then \
        echo "Build CA bundle is missing or empty. Check VKI_BUILD_CA_BUNDLE." >&2; \
        exit 1; \
    fi && \
    mkdir /opt/embedding-model && python -c "from urllib.request import urlretrieve; root='https://huggingface.co/intfloat/multilingual-e5-small/resolve/614241f622f53c4eeff9890bdc4f31cfecc418b3'; urlretrieve(root+'/tokenizer.json', '/opt/embedding-model/tokenizer.json'); urlretrieve(root+'/onnx/model.onnx', '/opt/embedding-model/model.onnx')"

FROM ${VKI_BASE_IMAGE} AS app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY backend/ /app/
COPY chrome-extension/ /opt/local-kb/chrome-extension/
ENV VKI_EXTENSION_DIR=/opt/local-kb/chrome-extension
USER 1000:1000
ENTRYPOINT ["python", "-m", "vki"]

FROM app AS semantic
COPY --from=semantic-assets /opt/embedding-runtime /opt/embedding-runtime
COPY --from=semantic-assets /opt/embedding-model /opt/embedding-model
ENV PYTHONPATH=/app:/opt/embedding-runtime VKI_EMBEDDING_MODEL_DIR=/opt/embedding-model

FROM app AS standard
