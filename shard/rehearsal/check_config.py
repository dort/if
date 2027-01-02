"""Refuse to start the rehearsal chain unless it is on its own network and nothing else.

    check_config.py -- COMMAND...   run COMMAND, which prints the resolved Compose
                                    document (`docker compose ... config --format json`)
    check_config.py --ready         wait until Docker reports every started container
                                    rightly placed and passing its own health check

Prints nothing about the configuration. Exits non-zero with one line naming
what is wrong. A command that fails is itself what is wrong: its output is
not read.

With --ready it asks Docker, after a start, for the project's containers and refuses unless they are exactly the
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
import time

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


def by_service(containers):
    """The containers keyed by service, or a sentence: the expected services and no others, each once."""
    seen = {}
    for container in containers:
        service = container.get("Config", {}).get("Labels", {}).get("com.docker.compose.service")
        if service in seen:
            return None, f"service {service} has more than one container"
        seen[service] = container
    unexpected = sorted(str(name) for name in set(seen) - SERVICES)
    if unexpected:
        return None, "the project has containers of services this script does not start: " + ", ".join(unexpected)
    missing = sorted(SERVICES - set(seen))
    if missing:
        return None, "missing from the running containers: " + ", ".join(missing)
    return seen, None


def placement_problem(containers):
    """What no waiting can mend: the wrong set of containers, or one not on the chain's network alone."""
    seen, found = by_service(containers)
    if found:
        return found
    for name in sorted(SERVICES):
        if set(seen[name].get("NetworkSettings", {}).get("Networks") or {}) != {PROJECT}:
            return f"the container of {name} is not attached to {PROJECT} alone"
    return None


def not_ready(containers):
    """The services whose container is not running, or whose own health check does not pass now.

    The health check of a node asks that node's /api/ready; a deploy queue's asks its
    /queue/status. Docker repeats it, so this is a present observation. A line in a log is not
    read: it shows that a node was once ready."""
    seen, _ = by_service(containers)
    return sorted(name for name in SERVICES if not is_ready(seen[name].get("State") or {}))


def is_ready(state):
    """Docker keeps the last health sample while a container is paused or restarting, so the
    state is read first: running, and explicitly neither paused nor restarting."""
    return (state.get("Status") == "running" and state.get("Running") is True
            and state.get("Paused") is False and state.get("Restarting") is False
            and (state.get("Health") or {}).get("Status") == "healthy")


def running_problem(containers):
    """For what `docker inspect` reports of the project's containers: a sentence, or None.

    The expected services and no others must be there, each once, running, attached to the
    chain's network alone. A listing that is empty or short is a problem: it must not read as
    nothing being wrong."""
    found = placement_problem(containers)
    if found:
        return found
    seen, _ = by_service(containers)
    for name in sorted(SERVICES):
        if not seen[name].get("State", {}).get("Running"):
            return f"the container of {name} is not running"
    return None


def containers_from_docker(run):
    """(containers, None), or (None, a sentence). `run` takes a command and returns its exit status and output.

    Each command's exit status is read by itself: output printed by a command that failed is not used."""
    listing = run(["docker", "ps", "-aq", "--filter", "label=com.docker.compose.project=" + PROJECT])
    if listing.returncode != 0:
        return None, "the listing of the chain's containers failed"
    ids = listing.stdout.split()
    if not ids:
        return None, "no container of the chain was listed"
    inspection = run(["docker", "inspect", *ids])
    if inspection.returncode != 0:
        return None, "the inspection of the chain's containers failed"
    try:
        containers = json.loads(inspection.stdout)
    except ValueError:
        containers = None
    if not isinstance(containers, list):
        return None, "no listing of the running containers was read"
    if len(containers) != len(ids):
        return None, f"the inspection returned {len(containers)} of {len(ids)} listed containers"
    return containers, None


def running_problem_from_docker(run):
    containers, found = containers_from_docker(run)
    return found or running_problem(containers)


def wait_until_ready(run, deadline=300, pause=5, sleep=time.sleep):
    """None once every container is placed rightly and ready; otherwise a sentence.

    A failed command or a wrong placement is returned at once. Containers not yet ready are
    waited for until the deadline and then named."""
    waited = 0
    while True:
        containers, found = containers_from_docker(run)
        found = found or placement_problem(containers)
        if found:
            return found
        waiting = not_ready(containers)
        if not waiting:
            return None
        if waited >= deadline:
            return f"not ready after {deadline}s: " + ", ".join(waiting)
        sleep(pause)
        waited += pause


def run(command):
    return subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)


if __name__ == "__main__":
    if sys.argv[1:] == ["--ready"]:
        found = wait_until_ready(run)
        if found:
            sys.exit(found + ". Stop the chain with: shard/rehearsal/up.sh down")
    elif sys.argv[1:2] == ["--"] and len(sys.argv) > 2:
        found = problem_from_command(run, sys.argv[2:])
        if found:
            sys.exit(found + ". Not started.")
    else:
        sys.exit(__doc__)
