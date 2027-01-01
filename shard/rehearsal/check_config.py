"""Refuse to start the rehearsal chain unless it is on its own network and nothing else.

Reads the resolved Compose document (`docker compose config --format json`) on
standard input. Prints nothing about the configuration. Exits non-zero with one
line naming what is wrong.

The check follows Codex's review of the first version, which compared only the
name of one network: a service given a second network passed it.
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


if __name__ == "__main__":
    found = problem_in_text(sys.stdin.read())
    if found:
        sys.exit(found + ". Not started.")
