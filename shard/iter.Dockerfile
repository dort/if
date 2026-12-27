# Image for iter. Build from the repository root: docker build -f shard/iter.Dockerfile .
FROM python@sha256:608ead88b4be5e5f73e861b3fc7cc07076c9565a907051140a252e4d7be36534
# python:3.13-slim

# git, so that iter can clone and push to the project's repository. The
# credential is entered by the owner with shard/enter-github-token.sh.
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt /tmp/requirements/requirements.txt
COPY shard/requirements.txt /tmp/requirements/shard/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements/requirements.txt && rm -r /tmp/requirements

# iter/utils.py imports chain_llm from the directory above iter/.
COPY chain_llm /opt/chain_llm
COPY iter /opt/iter
COPY shard/iter-entrypoint.sh /opt/iter-entrypoint.sh

RUN useradd --uid 10002 --no-create-home iter && mkdir /work && chown iter /work
USER iter
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 TERM=xterm-256color HOME=/tmp
# The revision of this repository the image was built from, set by shard/up.sh. It is readable inside
# the container (echo $IF_REVISION) and from the host (shard/show-revision.sh).
ARG IF_REVISION=unrecorded
ENV IF_REVISION=$IF_REVISION
LABEL if.revision=$IF_REVISION
ENTRYPOINT ["/opt/iter-entrypoint.sh"]
