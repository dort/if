"""Refuse to start the rehearsal chain unless it is on its own network and nothing else.

    check_config.py -- COMMAND...   run COMMAND, which prints the resolved Compose
                                    document (`docker compose ... config --format json`)
    check_config.py --running       ask Docker about the started containers

Prints nothing about the configuration. Exits non-zero with one line naming
what is wrong. A command that fails is itself what is wrong: its output is
not read.

With --running it asks Docker, after a start, for the project's containers and refuses unless they are exactly the
expected services, each once, running, and attached to the chain's network
alone.

Both checks follow Codex's reviews. The first version compared only the name
of one network, so a service given a second network passed it. The first
check after a start looped over whatever a listing returned, so an empty or
failed listing read as nothing being wrong. The second accepted a ninth
service of the project on another network, and output from an inspection
that had failed.
"""
import json
import subprocess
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
        if not str(service.get("container_name") or "").startswith("rehearsal."):
            return f"service {name} would not get a container name beginning with rehearsal."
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


def problem_from_command(run, command):
    """The same for the document that `command` prints. Output of a command that failed is not used."""
    resolved = run(command)
    if resolved.returncode != 0:
        return "resolving the configuration failed"
    return problem_in_text(resolved.stdout)


def running_problem(containers):
    """The same for what `docker inspect` reports of the project's containers after a start.

    The expected services and no others must be there, each once, running, attached to the
    chain's network alone.
    A listing that is empty or short is a problem: it must not read as nothing being wrong."""
    seen = {}
    for container in containers:
        service = container.get("Config", {}).get("Labels", {}).get("com.docker.compose.service")
        if service in seen:
            return f"service {service} has more than one container"
        seen[service] = container
    unexpected = sorted(str(name) for name in set(seen) - SERVICES)
    if unexpected:
        return "the project has containers of services this script does not start: " + ", ".join(unexpected)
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


def running_problem_from_docker(run):
    """The same, read from Docker. `run` takes a command and returns its exit status and output.

    Each command's exit status is read by itself: output printed by a command that failed is not used."""
    listing = run(["docker", "ps", "-aq", "--filter", "label=com.docker.compose.project=" + PROJECT])
    if listing.returncode != 0:
        return "the listing of the chain's containers failed"
    ids = listing.stdout.split()
    if not ids:
        return "no container of the chain was listed"
    inspection = run(["docker", "inspect", *ids])
    if inspection.returncode != 0:
        return "the inspection of the chain's containers failed"
    found = running_problem_in_text(inspection.stdout)
    if found:
        return found
    rows = len(json.loads(inspection.stdout))
    if rows != len(ids):
        return f"the inspection returned {rows} of {len(ids)} listed containers"
    return None


def run(command):
    return subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)


if __name__ == "__main__":
    if sys.argv[1:] == ["--running"]:
        found = running_problem_from_docker(run)
        if found:
            sys.exit(found + ". Stop the chain with: shard/rehearsal/up.sh down")
    elif sys.argv[1:2] == ["--"] and len(sys.argv) > 2:
        found = problem_from_command(run, sys.argv[2:])
        if found:
            sys.exit(found + ". Not started.")
    else:
        sys.exit(__doc__)
