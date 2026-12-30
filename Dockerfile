# keepbest's server mode in a container: docs/SERVER.md, "In a container".
#
# keepbest starts media-optimizer as a program of its own, so both have to be in one container:
# with --build-arg BASE=media-optimizer, media-optimizer's image, this one has both.
ARG BASE=docker.io/library/python:3.13-slim-trixie
FROM $BASE

# ffmpeg compares videos; media-optimizer's image brings its own.
RUN if ! command -v ffmpeg; then \
        apt-get update \
     && apt-get install -y --no-install-recommends ffmpeg \
     && rm -rf /var/lib/apt/lists/*; \
    fi

# (pip's cache folder: in media-optimizer's image it would be made in /config, as root's)
COPY . /tmp/keepbest
RUN XDG_CACHE_HOME=/tmp/cache pip install --no-cache-dir --disable-pip-version-check --root-user-action=ignore \
        "/tmp/keepbest[jxl]" \
 && rm -rf /tmp/keepbest /tmp/cache

# Settings, state and caches: one volume, for whatever user the container runs as.
RUN mkdir -p /config && chmod 0777 /config
ENV HOME=/config \
    XDG_CONFIG_HOME=/config \
    XDG_STATE_HOME=/config/state \
    XDG_CACHE_HOME=/config/cache \
    NO_COLOR=1
VOLUME /config

# Python as a container's first process ignores SIGTERM.
STOPSIGNAL SIGINT
EXPOSE 8081 8082
ENTRYPOINT ["keepbest"]
CMD ["--help"]
