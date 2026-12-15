# AgentCake on a server as one container: the whole program (one process, one SQLite database) on python:3.14-slim,
# installed from the release wheel. SERVER.md, "Install with Docker Compose", says how to set up and run it.
#
# Each release publishes this image as ghcr.io/tartini-ai/agentcake:<version>, for linux/amd64 and linux/arm64: GitHub
# builds this file in the published release folder (.github/workflows/image.yml), and docker-compose.yml pulls it.
# To build it yourself, in the release folder (agentcake-<version>-py3-none-any.whl, checked against the release's
# SHA256SUMS, alone in dist/ next to this file): `docker compose build`, which gives it the name docker-compose.yml
# pulls, so Compose then uses that image (SERVER.md, "AgentCake's image"); `docker compose up -d` builds it too when it
# can't pull it. Nothing is compiled: the wheel has no dependencies, and .dockerignore lets only the wheel into the
# build. Nothing is downloaded but the base image. The city database the visitor's country, region and city are looked
# up in is not in the image: AgentCake downloads it into the data volume at its
# first check, minutes after it starts, as with systemd (agentcake/updates.py, while lists_auto_update is on;
# `agentcake lists update` does it at once). Built into the image, it took most of a build's time and memory on a
# server with 1 GB.
#
# Run it on the host's network (`docker run --network host`). The local page (dashboard, sessions, replay, settings)
# listens on 127.0.0.1 only: in a network of its own that is the container's loopback, which no tunnel reaches; on
# the host's network it is the server's 127.0.0.1. The public listener binds what the public_listen setting says;
# EXPOSE names its port as SERVER.md sets it up.
#
# The image is reproducible bit for bit: built from the same release folder as .github/workflows/image.yml builds it
# (with the BuildKit release it pins, its labels, BuildKit's provenance off, the release's time as SOURCE_DATE_EPOCH,
# which is the time of every file in the folder, and rewrite-timestamp, into an OCI image), each platform's image is
# the same on any day and any machine. So the base image is named by its digest, which
# `python3 -I tools/release.py refresh` moves to the newest python:3.14-slim before each release, and each stage
# declares SOURCE_DATE_EPOCH, so that its RUN steps see that time as well: pip then writes bytecode checked by hash
# rather than by the time it ran, and useradd dates the account's password on the release's day. Without
# SOURCE_DATE_EPOCH (`docker compose build`) the build runs as before. SERVER.md ("AgentCake's image") says how to
# rebuild the published image and compare.
#
# Modelled on PostHog 1.0.0's production.Dockerfile and .dockerignore (github.com/PostHog/posthog, tag 1.0.0, commit
# ab887730, MIT): a python -slim image, one process, one exposed port, an allow-listed build context.

ARG PYTHON_IMAGE=python:3.14-slim@sha256:03d49e06b761277805c529646a538515c22d7b1e2240fc62b704b0e027a2ae2e

# The wheel is installed in a stage of its own, so the final image does not carry the wheel file. It is installed by
# its file name: the file, checked against SHA256SUMS, is the version pin, and pip refuses two versions at once.
FROM ${PYTHON_IMAGE} AS install
ARG SOURCE_DATE_EPOCH
COPY dist/ /tmp/wheels/
RUN python3 -m pip install --no-cache-dir --no-index --no-deps --disable-pip-version-check --root-user-action=ignore \
        --no-warn-script-location --prefix=/install /tmp/wheels/agentcake-*.whl

FROM ${PYTHON_IMAGE}
ARG SOURCE_DATE_EPOCH
# A fixed user id, so that a host folder can be handed to the container: chown 10001:10001 <folder>.
ARG CAKE_UID=10001
ARG PUBLIC_PORT=8080
COPY --from=install /install /usr/local
RUN groupadd --gid "${CAKE_UID}" cake \
    && useradd --uid "${CAKE_UID}" --gid cake --home-dir /var/lib/cake --no-create-home --shell /usr/sbin/nologin cake \
    && install -d -o cake -g cake -m 700 /var/lib/cake
# The data folder (settings, database, the server-half secret), a volume so that it outlives the container.
ENV CAKE_HOME=/var/lib/cake
VOLUME ["/var/lib/cake"]
USER ${CAKE_UID}:${CAKE_UID}
EXPOSE ${PUBLIC_PORT}
# As PID 1, Python has no handler for SIGTERM and the kernel does not apply the default action to PID 1, so
# `docker stop` would wait and then kill; SIGINT has Python's own handler, which ends `serve`.
STOPSIGNAL SIGINT
# `agentcake status` asks the local page's /api/health on the configured port: exit 0 when it answers, 1 when not. It
# waits health_timeout_s for the answer, so a server that does not answer fails the check within seconds. The timeout
# here is Docker's default, 30 s: on a server with one slow or shared CPU, starting the check's Python alone can take
# seconds, and 5 s showed a working server as unhealthy. Docker only marks the container unhealthy then; a serve that
# stops answering ends itself, so that the restart policy starts it again (agentcake/liveness.py, docker-compose.yml).
HEALTHCHECK --interval=30s --timeout=30s --start-period=10s --retries=3 \
    CMD ["python3", "-I", "-m", "agentcake", "status"]
# -I: nothing is imported from the working folder or PYTHON* variables, as in deploy/cake.service.
ENTRYPOINT ["python3", "-I", "-m", "agentcake"]
CMD ["serve"]
