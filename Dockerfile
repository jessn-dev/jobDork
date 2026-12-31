# syntax=docker/dockerfile:1

# The base image, pinned by digest: a tag like 3.14-alpine can be re-pointed at
# different contents, a digest cannot. Dependabot proposes updates to both
# FROM lines below.
# Python 3.14 is the newest stable release, supported until October 2030.
# Alpine, not Debian slim: scanned on 2026-09-29, the slim image carried 44
# high-severity findings in system packages with no fix released (util-linux,
# ncurses, perl), none of which jobdork uses; Alpine carried none, and is
# 159 MB against 278 MB. The full test suite passes on it.

# ── Stage 1: build ────────────────────────────────────────────────────────────
FROM python:3.14-alpine@sha256:9d944bbbe74e157fd2489f44c5217fdf29c5edde90a11f1a99626570ae0ce193 AS builder

WORKDIR /build
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1

# Every dependency is installed at an exact version and refused unless its
# checksum matches requirements.lock, so a tampered release on PyPI cannot get
# in. Regenerate the lock after changing pyproject.toml; the command is at the
# top of requirements.lock, run inside this same base image.
COPY requirements.lock pyproject.toml README.md ./
COPY jobdork/ ./jobdork/

RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"
# jobdork itself is built into a wheel from the copied source, then that file
# is installed: pip cannot check a hash on a source folder, and OpenSSF
# Scorecard counts `pip install .` as an unpinned download (code scan #26).
# --no-deps: everything it needs came from the lock above.
RUN pip install --require-hashes -r requirements.lock \
    && pip wheel --no-deps --no-build-isolation --wheel-dir /tmp/wheel . \
    && pip install --no-deps /tmp/wheel/*.whl \
    # The running app never installs anything: no pip in the final image.
    && pip uninstall -y pip


# ── Stage 2: runtime ──────────────────────────────────────────────────────────
# The same base as the build stage; keep the two digests equal.
FROM python:3.14-alpine@sha256:9d944bbbe74e157fd2489f44c5217fdf29c5edde90a11f1a99626570ae0ce193

LABEL org.opencontainers.image.title="jobdork" \
      org.opencontainers.image.source="https://github.com/jessn-dev/jobDork" \
      org.opencontainers.image.licenses="GPL-3.0-or-later"

# Fixes Alpine has published that the newest base image does not carry yet:
# CVE-2026-124747 (busybox), CVE-2026-119586, CVE-2026-154739 and
# CVE-2026-154740 (sqlite). The lowest fixed
# version is named, so an older one fails the build. Remove this when the base
# image has them.
RUN apk add --no-cache --upgrade \
        "busybox>=1.38.0-r12" "busybox-binsh>=1.38.0-r12" \
        "ssl_client>=1.38.0-r12" "sqlite-libs>=3.54.1-r2"

# A non-root user with a fixed id, 1000: the folders mounted from a NAS or a
# server (data/, and config.yaml if one is mapped) must be writable by it, and a known id makes
# that one command on any system: chown -R 1000:1000 <the folder>. 1000 is
# also the first user on most Linux systems and NAS, often the owner already.
RUN addgroup -S -g 1000 appgroup && adduser -S -D -H -u 1000 -G appgroup appuser \
    # The base image's own pip, which nothing here needs: an installer left in
    # an image is a way to add code to it.
    && python -m pip uninstall -y --root-user-action=ignore pip

WORKDIR /app

# The app's code is owned by root and read-only to the user it runs as, so
# nothing running as that user can rewrite jobdork itself.
COPY --from=builder /opt/venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

# 127.0.0.1 inside the container is unreachable through a published port, so
# `serve` binds 0.0.0.0 here (and only where a container marker file exists).
# Publish it to the host's loopback only, on the same port on both sides:
# the Host check compares the port.
#   docker run --rm -p 127.0.0.1:8765:8765 \
#     -v "$PWD/config.yaml:/app/config.yaml" \
#     -v "$PWD/.env:/app/.env:ro" \
#     -v "$PWD/data:/app/data" -v "$PWD/out:/app/out" jobdork
# The dashboard edits config.yaml, so that mount is not read-only.
# To open it from another computer (a NAS opened from a laptop), publish the
# port to the network instead and name the address it is opened by:
#   -p 8765:8765 -e JOBDORK_ALLOW_HOSTS=192.168.1.50
# The access token is still required; see docs/run/nas.md. An address outside
# Tailscale also needs HTTPS (JOBDORK_TLS_CERT, JOBDORK_TLS_KEY) or
# JOBDORK_ALLOW_HTTP=1, or the token would cross the network in plain text.
ENV JOBDORK_IN_CONTAINER=1

# Print as it happens. Without this Python holds output back when it is not
# writing to a terminal, and the startup line with the access token never
# reaches the container's log, which is the only place to read it.
ENV PYTHONUNBUFFERED=1

# The uploaded resume and every generated document (cover letters, CVs,
# reviews) go to data/documents, inside the volume that keeps scan results
# and settings, so they survive a restart. For a shared machine where nothing
# personal should outlive a run, add `-e JOBDORK_TEMP_DOCS=/tmp/jobdork`: a
# temporary folder emptied when the dashboard starts and when it stops.
ENV JOBDORK_DOCS_DIR=/app/data/documents

# Directories the app writes to. No config.yaml or .env is baked in: an empty
# config.yaml does not load, so `serve` would exit at once. Mount your own;
# the example is here to copy from.
COPY config.example.yaml ./
RUN mkdir -p data out logs /tmp/jobdork \
    && chown appuser:appgroup data out logs /tmp/jobdork \
    && chmod 700 /tmp/jobdork

USER 1000:1000
EXPOSE 8765

ENTRYPOINT ["jobdork"]
# There is no browser in the container to open.
CMD ["serve", "--no-open"]
