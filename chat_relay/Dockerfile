# Image for the Telegram relay. Build from the repository root: docker build -f chat_relay/Dockerfile .
FROM python@sha256:608ead88b4be5e5f73e861b3fc7cc07076c9565a907051140a252e4d7be36534
# python:3.13-slim

COPY chat_relay/telegram_relay.py /app/telegram_relay.py

# A fixed unprivileged user. The compose file gives this user the memory-only
# directory that holds the bot token.
RUN useradd --uid 10003 --no-create-home relay
USER relay
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
# The revision of this repository the image was built from, set by shard/up.sh. It is readable inside
# the container (echo $IF_REVISION) and from the host (shard/show-revision.sh).
ARG IF_REVISION=unrecorded
ENV IF_REVISION=$IF_REVISION
LABEL if.revision=$IF_REVISION
ENTRYPOINT ["python", "/app/telegram_relay.py"]
