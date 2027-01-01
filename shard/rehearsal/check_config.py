"""Refuse to start the rehearsal chain unless it is on its own network and nothing else.

Reads the resolved Compose document (`docker compose config --format json`) on
standard input. Prints nothing about the configuration. Exits non-zero with one
line naming what is wrong.

With --running it reads `docker inspect` output for the project's containers
instead, after a start, and refuses unless every expected service is there
once, running, and attached to the chain's network alone.

Both checks follow Codex's reviews. The first version compared only the name
of one network, so a service given a second network passed it. The first
check after a start looped over whatever a listing returned, so an empty or
failed listing read as nothing being wrong.
"""
import json
import sys

PROJECT = "if-rehearsal"
SERVICES = frozenset(("boot", "validator1", "validator2", "validator3", "readonly",
                      "deploy-queue1", "deploy-queue2", "deploy-queue3"))


def problem(spec):
    """One sentence naming the first thing wrong with the resolved document, or None."""
    if spec.get("name") != PROJECT:
        return f"unexpected project name: expected {PROJECT}"
    network = spec.get("networks", {}).get("f1r3fly", {})
    if network.get("name") != PROJECT or network.get("external"):
        return f"unexpected network: the chain's network must be {PROJECT} and created by this project"
    for name in sorted(SERVICES):
        service = spec.get("services", {}).get(name)
        if service is None:
            return f"service {name} is missing"
        if service.get("network_mode") or set(service.get("networks") or {}) != {"f1r3fly"}:
            return f"service {name} is not on the chain's network alone"
        if not set(service.get("depends_on") or {}) <= SERVICES:
            return f"service {name} depends on a service that is not started"
    return None


def problem_in_text(text):
    """The same for the text Compose printed. Text that is not a document is itself a problem."""
    try:
        spec = json.loads(text)
    except ValueError:
        spec = None
    if not isinstance(spec, dict):
        return "no resolved configuration was read: docker compose config printed none"
    return problem(spec)


def running_problem(containers):
    """The same for what `docker inspect` reports of the project's containers after a start.

    Every expected service must be there once, running, attached to the chain's network alone.
    A listing that is empty or short is a problem: it must not read as nothing being wrong."""
    seen = {}
    for container in containers:
        service = container.get("Config", {}).get("Labels", {}).get("com.docker.compose.service")
        if service in seen:
            return f"service {service} has more than one container"
        seen[service] = container
    missing = sorted(SERVICES - set(seen))
    if missing:
        return "missing from the running containers: " + ", ".join(missing)
    for name in sorted(SERVICES):
        container = seen[name]
        if not container.get("State", {}).get("Running"):
            return f"the container of {name} is not running"
        if set(container.get("NetworkSettings", {}).get("Networks") or {}) != {PROJECT}:
            return f"the container of {name} is not attached to {PROJECT} alone"
    return None


def running_problem_in_text(text):
    try:
        containers = json.loads(text)
    except ValueError:
        containers = None
    if not isinstance(containers, list):
        return "no listing of the running containers was read"
    return running_problem(containers)


if __name__ == "__main__":
    if sys.argv[1:] == ["--running"]:
        found = running_problem_in_text(sys.stdin.read())
        if found:
            sys.exit(found + ". Stop the chain with: shard/rehearsal/up.sh down")
    else:
        found = problem_in_text(sys.stdin.read())
        if found:
            sys.exit(found + ". Not started.")
