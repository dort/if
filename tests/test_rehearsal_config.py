"""The rehearsal chain must be on its own network and nothing else.

shard/rehearsal/check_config.py reads the resolved Compose document before
anything is started. These cases are synthetic documents."""
import copy
import importlib.util
import unittest
from pathlib import Path

PATH = Path(__file__).resolve().parents[1] / "shard" / "rehearsal" / "check_config.py"
SERVICES = ("boot", "validator1", "validator2", "validator3", "readonly",
            "deploy-queue1", "deploy-queue2", "deploy-queue3")


def load():
    spec = importlib.util.spec_from_file_location("check_config", PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def document():
    services = {name: {"networks": {"f1r3fly": None}} for name in SERVICES}
    services["deploy-queue1"]["depends_on"] = {"validator1": {"condition": "service_started"}}
    services["prometheus"] = {"networks": {"f1r3fly": None}}
    return {"name": "if-rehearsal", "networks": {"f1r3fly": {"name": "if-rehearsal"}}, "services": services}


class RehearsalConfigTests(unittest.TestCase):
    def setUp(self):
        self.problem = load().problem

    def test_the_intended_document_is_accepted(self):
        self.assertIsNone(self.problem(document()))

    def test_another_project_name_is_refused(self):
        spec = document()
        spec["name"] = "docker"
        self.assertIn("project", self.problem(spec))

    def test_the_live_network_name_is_refused(self):
        spec = document()
        spec["networks"]["f1r3fly"]["name"] = "f1r3fly"
        self.assertIn("network", self.problem(spec))

    def test_an_external_network_is_refused(self):
        spec = document()
        spec["networks"]["f1r3fly"]["external"] = True
        self.assertIn("network", self.problem(spec))

    def test_a_second_network_on_one_service_is_refused(self):
        spec = document()
        spec["networks"]["other"] = {"name": "f1t3r-test"}
        spec["services"]["readonly"]["networks"]["other"] = None
        self.assertIn("readonly", self.problem(spec))

    def test_a_service_on_the_host_network_is_refused(self):
        spec = document()
        spec["services"]["validator2"]["network_mode"] = "host"
        self.assertIn("validator2", self.problem(spec))

    def test_a_service_with_no_network_listed_is_refused(self):
        spec = document()
        del spec["services"]["boot"]["networks"]
        self.assertIn("boot", self.problem(spec))

    def test_a_dependency_outside_the_started_services_is_refused(self):
        spec = document()
        spec["services"]["readonly"]["depends_on"] = {"prometheus": {"condition": "service_started"}}
        self.assertIn("readonly", self.problem(spec))

    def test_a_missing_service_is_refused(self):
        spec = document()
        del spec["services"]["deploy-queue3"]
        self.assertIn("deploy-queue3", self.problem(spec))

    def test_an_empty_document_is_refused(self):
        self.assertIn("project", self.problem({}))

    def test_text_that_is_not_a_document_is_refused_with_a_sentence(self):
        self.assertIn("no resolved configuration", load().problem_in_text(""))
        self.assertIn("no resolved configuration", load().problem_in_text("services: ["))
        self.assertIn("no resolved configuration", load().problem_in_text("[]"))

    def test_a_service_not_started_may_differ(self):
        spec = copy.deepcopy(document())
        spec["services"]["prometheus"]["networks"]["other"] = None
        self.assertIsNone(self.problem(spec))


if __name__ == "__main__":
    unittest.main()
