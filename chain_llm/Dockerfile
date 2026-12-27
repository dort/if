# Image for the bridge (and, for tests, the fake provider).
# Build from the repository root: docker build -f chain_llm/Dockerfile .
FROM python@sha256:608ead88b4be5e5f73e861b3fc7cc07076c9565a907051140a252e4d7be36534
# python:3.13-slim

COPY shard/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt && rm /tmp/requirements.txt

COPY chain_llm /app/chain_llm
WORKDIR /app

# A fixed unprivileged user. The compose file gives this user the state volume
# and the memory-only directory that holds the provider key.
RUN useradd --uid 10001 --no-create-home bridge && mkdir /var/lib/bridge && chown bridge /var/lib/bridge
USER bridge
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
# The revision of this repository the image was built from, set by shard/up.sh. It is readable inside
# the container (echo $IF_REVISION) and from the host (shard/show-revision.sh).
ARG IF_REVISION=unrecorded
ENV IF_REVISION=$IF_REVISION
LABEL if.revision=$IF_REVISION
ENTRYPOINT ["python", "-m", "chain_llm.bridge"]
