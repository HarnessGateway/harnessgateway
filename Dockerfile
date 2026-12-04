# syntax=docker/dockerfile:1
# The platform image: the program, and the Docker client the runner's driver starts sandboxes with. The API, the
# runner, and the proxy all run from it: what each may hold is said where it is started (the Compose file).
#
# The base is Chainguard's Wolfi, pinned by digest: its packages (Python, the Docker client) are rebuilt as fixes
# land, which is what lets the scan in CI pass, on every change and every week. The Python environment is exactly
# what uv.lock pins, so two builds of one commit agree. uv stays in the image: an edition's image installs its
# package into this environment with it.
FROM cgr.dev/chainguard/wolfi-base@sha256:37b0731176b66bf79b928f00b7f0c650d18c633a862ac6b131eef58d2072e709

USER 0
WORKDIR /src
COPY pyproject.toml uv.lock README.md LICENSE ./
COPY src ./src
COPY console ./console
COPY packages ./packages
COPY environments ./environments
RUN apk add --no-cache python-3.13 uv docker-cli ca-certificates-bundle \
 && UV_PROJECT_ENVIRONMENT=/opt/harnessgateway UV_NO_CACHE=1 UV_PYTHON_DOWNLOADS=never \
      uv sync --locked --no-dev --no-editable --python /usr/bin/python3.13 \
 && cd / && rm -rf /src

WORKDIR /
# What this image is: its own name and tag, which `harnessgateway compose` writes into the Compose file it prints,
# and the extensions it carries. The core carries none; an edition's image sets both to its own.
ARG HG_IMAGE=ghcr.io/harnessgateway/harnessgateway:1.0.0
ENV PATH=/opt/harnessgateway/bin:/usr/bin:/bin PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    HG_IMAGE=${HG_IMAGE} HG_EXTENSIONS=
LABEL org.opencontainers.image.title="harnessgateway" \
      org.opencontainers.image.source="https://github.com/HarnessGateway/harnessgateway" \
      org.opencontainers.image.licenses="Apache-2.0"
EXPOSE 8000 8001 8080
CMD ["harnessgateway", "--help"]
