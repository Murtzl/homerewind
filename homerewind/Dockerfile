# Since Supervisor 2026.04.0 the base image must be named here: build.yaml and
# the BUILD_FROM default are gone. Pinned for reproducible builds.
# HA no longer publishes updated 3.12 images, so the add-on runs on 3.13;
# the package itself supports Python 3.12+ and CI tests both.
FROM ghcr.io/home-assistant/base-python:3.13-alpine3.24-2026.11.1

RUN apk add --no-cache git

# The watcher is a long-running Python process: do not buffer its log output.
ENV PYTHONUNBUFFERED=1

WORKDIR /opt/homerewind
COPY pyproject.toml ./
COPY src ./src
RUN pip install --no-cache-dir . && rm -rf /opt/homerewind/build

COPY run.sh /run.sh
RUN chmod a+x /run.sh

WORKDIR /
CMD [ "/run.sh" ]

ARG BUILD_VERSION
LABEL \
    io.hass.version="${BUILD_VERSION}" \
    io.hass.type="app" \
    io.hass.arch="aarch64|amd64" \
    org.opencontainers.image.title="HomeRewind" \
    org.opencontainers.image.description="Automatic git versioning of Home Assistant configuration" \
    org.opencontainers.image.source="https://github.com/Murtzl/homerewind" \
    org.opencontainers.image.licenses="MIT"
