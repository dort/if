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
    services = {name: {"networks": {"f1r3fly": None}, "container_name": "rehearsal." + name}
                for name in SERVICES}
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

    def test_a_container_name_of_the_live_shard_is_refused(self):
        spec = document()
        spec["services"]["boot"]["container_name"] = "rnode.bootstrap"
        self.assertIn("boot", self.problem(spec))

    def test_a_service_without_a_container_name_is_refused(self):
        spec = document()
        del spec["services"]["validator3"]["container_name"]
        self.assertIn("validator3", self.problem(spec))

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


def inspected(names=SERVICES, networks=("if-rehearsal",), running=True, health="healthy"):
    return [{"Name": "/rehearsal." + name,
             "State": {"Status": "running" if running else "exited", "Running": running, "Paused": False,
                       "Restarting": False, "Health": {"Status": health}},
             "Config": {"Labels": {"com.docker.compose.service": name}},
             "NetworkSettings": {"Networks": {n: {} for n in networks}}} for name in names]


class ResolvedCommandTests(unittest.TestCase):
    """The resolved document is accepted only from a command that succeeded."""
    def setUp(self):
        self.problem = load().problem_from_command

    def result(self, returncode, spec):
        import json
        return lambda command: type("R", (), {"returncode": returncode, "stdout": json.dumps(spec)})()

    def test_a_good_document_from_a_successful_command_is_accepted(self):
        self.assertIsNone(self.problem(self.result(0, document()), ["config"]))

    def test_a_good_document_from_a_failed_command_is_refused(self):
        self.assertIn("failed", self.problem(self.result(1, document()), ["config"]))

    def test_a_bad_document_from_a_successful_command_is_refused(self):
        spec = document()
        spec["name"] = "docker"
        self.assertIn("project", self.problem(self.result(0, spec), ["config"]))


class RehearsalRunningTests(unittest.TestCase):
    """What `docker inspect` reports for the started containers."""
    def setUp(self):
        self.problem = load().running_problem

    def test_all_eight_on_the_one_network_are_accepted(self):
        self.assertIsNone(self.problem(inspected()))

    def test_a_second_network_on_one_container_is_refused(self):
        containers = inspected()
        containers[4]["NetworkSettings"]["Networks"]["f1t3r-test"] = {}
        self.assertIn("readonly", self.problem(containers))

    def test_a_missing_service_is_refused(self):
        self.assertIn("readonly", self.problem(inspected([n for n in SERVICES if n != "readonly"])))

    def test_an_empty_listing_is_refused(self):
        self.assertIn("missing", self.problem([]))

    def test_a_container_that_is_not_running_is_refused(self):
        containers = inspected()
        containers[2]["State"]["Running"] = False
        self.assertIn("validator2", self.problem(containers))

    def test_a_container_on_no_network_is_refused(self):
        self.assertIn("boot", self.problem(inspected(networks=())))

    def test_two_containers_for_one_service_are_refused(self):
        self.assertIn("validator1", self.problem(inspected() + inspected(["validator1"])))

    def test_a_ninth_service_of_the_project_is_refused(self):
        containers = inspected() + inspected(["prometheus"], ["other"])
        self.assertIn("prometheus", self.problem(containers))

    def test_a_ninth_service_on_the_same_network_is_refused(self):
        self.assertIn("prometheus", self.problem(inspected() + inspected(["prometheus"])))


class Result:
    def __init__(self, returncode, stdout):
        self.returncode, self.stdout = returncode, stdout


def docker(listed, listing_exit=0, inspection=None, inspection_exit=0):
    """Stands in for running a command: the listing of IDs, then their inspection."""
    import json

    def run(command):
        if command[1] == "ps":
            return Result(listing_exit, "".join(i + "\n" for i in listed))
        assert command[1] == "inspect" and command[2:] == list(listed), command
        return Result(inspection_exit, json.dumps(inspected() if inspection is None else inspection))
    return run


EIGHT = tuple("id%d" % n for n in range(8))


class RehearsalDockerTests(unittest.TestCase):
    """The two commands read after a start, each with its own exit status."""
    def setUp(self):
        self.problem = load().running_problem_from_docker

    def test_eight_listed_and_eight_inspected_are_accepted(self):
        self.assertIsNone(self.problem(docker(EIGHT)))

    def test_a_failed_listing_is_refused_even_with_ids_printed(self):
        self.assertIn("listing", self.problem(docker(EIGHT, listing_exit=1)))

    def test_an_empty_listing_is_refused(self):
        self.assertIn("no container", self.problem(docker(())))

    def test_a_failed_inspection_is_refused_even_with_good_output(self):
        self.assertIn("inspection", self.problem(docker(EIGHT + ("id8",), inspection_exit=1)))

    def test_an_inspection_that_printed_no_listing_is_refused(self):
        for output in ("", "{}", "not json"):
            run = lambda command: Result(0, "id0\n" if command[1] == "ps" else output)
            self.assertIn("no listing", self.problem(run))

    def test_fewer_rows_than_ids_are_refused(self):
        self.assertIn("8 of 9", self.problem(docker(EIGHT + ("id8",))))


def rounds(*listings):
    """Stands in for Docker over several rounds: each round is one listing and one inspection."""
    import json
    remaining = list(listings)
    state = {}

    def run(command):
        if command[1] == "ps":
            state["now"] = remaining.pop(0) if len(remaining) > 1 else remaining[0]
            if state["now"] == "listing fails":
                return Result(1, "id0\n")
            return Result(0, "".join("id%d\n" % n for n in range(len(state["now"]))))
        return Result(0, json.dumps(state["now"]))
    return run


class ReadinessTests(unittest.TestCase):
    """Ready means every container's own health check passes now; a log line is not read."""
    def setUp(self):
        self.module = load()

    def wait(self, *listings, deadline=10):
        slept = []
        problem = self.module.wait_until_ready(rounds(*listings), deadline=deadline, pause=5,
                                               sleep=slept.append)
        return problem, slept

    def test_eight_healthy_containers_are_ready_at_once(self):
        self.assertEqual(self.wait(inspected()), (None, []))

    def test_a_starting_container_is_waited_for(self):
        starting = inspected()
        starting[2]["State"]["Health"]["Status"] = "starting"
        self.assertEqual(self.wait(starting, inspected()), (None, [5]))

    def test_a_container_never_healthy_is_named_after_the_deadline(self):
        unhealthy = inspected()
        unhealthy[2]["State"]["Health"]["Status"] = "unhealthy"
        problem, slept = self.wait(unhealthy)
        self.assertIn("validator2", problem)
        self.assertNotIn("validator1", problem)
        self.assertEqual(slept, [5, 5])

    def test_a_container_without_a_health_check_is_not_ready(self):
        bare = inspected()
        del bare[0]["State"]["Health"]
        self.assertIn("boot", self.wait(bare)[0])

    def test_a_second_network_is_refused_without_waiting(self):
        wrong = inspected()
        wrong[4]["NetworkSettings"]["Networks"]["f1t3r-test"] = {}
        problem, slept = self.wait(wrong, inspected())
        self.assertIn("readonly", problem)
        self.assertEqual(slept, [])

    def test_a_failed_listing_is_refused_without_waiting(self):
        problem, slept = self.wait("listing fails", inspected())
        self.assertIn("listing", problem)
        self.assertEqual(slept, [])

    def test_a_paused_container_with_a_healthy_sample_is_not_ready(self):
        paused = inspected()
        paused[2]["State"].update(Status="paused", Paused=True)
        self.assertIn("validator2", self.wait(paused)[0])

    def test_a_restarting_container_with_a_healthy_sample_is_not_ready(self):
        restarting = inspected()
        restarting[2]["State"].update(Status="restarting", Restarting=True)
        self.assertIn("validator2", self.wait(restarting)[0])

    def test_a_container_whose_state_lacks_the_flags_is_not_ready(self):
        bare = inspected()
        bare[1]["State"] = {"Running": True, "Health": {"Status": "healthy"}}
        self.assertIn("validator1", self.wait(bare)[0])

    def test_a_container_restarting_during_the_start_is_waited_for(self):
        self.assertEqual(self.wait(inspected(running=False), inspected()), (None, [5]))

    def test_a_container_that_stays_stopped_is_named_after_the_deadline(self):
        stopped = inspected()
        stopped[3]["State"]["Running"] = False
        self.assertIn("validator3", self.wait(stopped)[0])


if __name__ == "__main__":
    unittest.main()
