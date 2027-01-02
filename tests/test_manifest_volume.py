"""shard/manifest-volume.sh, run with a stand-in for Docker first on PATH.

The stand-in records each call's arguments, one per line, answers the two inspections, and for
`run` checks nothing itself: the tests read the recorded arguments. The script is copied into a
checkout whose name contains a space."""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPOSITORY = Path(__file__).resolve().parents[1]
STAND_IN = """#!/bin/sh
printf 'CALL\\n' >> "$LOG"
for argument in "$@"; do printf '%s\\n' "$argument" >> "$LOG"; done
case "$1 $2" in
    "volume inspect") [ "$3" = present ] || [ -n "$ANY_VOLUME" ] ;;
    "image inspect") [ -z "$NO_IMAGE" ] ;;
    "run --rm") echo "ran"; exit "${RUN_EXIT:-0}" ;;
    *) exit 64 ;;
esac
"""


class ManifestVolumeTests(unittest.TestCase):
    def setUp(self):
        self.top = Path(tempfile.mkdtemp())
        self.checkout = self.top / "work tree"
        (self.checkout / "shard").mkdir(parents=True)
        (self.checkout / "chain_llm").mkdir()
        shutil.copy(REPOSITORY / "shard" / "manifest-volume.sh", self.checkout / "shard")
        fake = self.top / "bin"
        fake.mkdir()
        (fake / "docker").write_text(STAND_IN)
        (fake / "docker").chmod(0o755)
        self.log = self.top / "log"
        self.environment = dict(os.environ, PATH=f"{fake}:{os.environ['PATH']}", LOG=str(self.log))
        self.saved = self.top / "saved manifest"
        self.saved.write_text("x\n")

    def call(self, *arguments, **extra):
        done = subprocess.run(["sh", str(self.checkout / "shard" / "manifest-volume.sh"), *arguments],
                              env=dict(self.environment, **extra), capture_output=True, text=True, cwd=self.top)
        calls = self.log.read_text().split("CALL\n")[1:] if self.log.exists() else []
        return done, [call.splitlines() for call in calls]

    def run_call(self, calls):
        runs = [call for call in calls if call[:1] == ["run"]]
        self.assertEqual(len(runs), 1)
        return runs[0]

    def test_take_mounts_the_volume_and_the_code_each_as_one_argument(self):
        done, calls = self.call("take", "present")
        self.assertEqual((done.returncode, done.stdout), (0, "ran\n"))
        run = self.run_call(calls)
        self.assertIn("present:/volume:ro", run)
        self.assertIn(f"{self.checkout}/chain_llm:/code/chain_llm:ro", run)
        self.assertEqual(run[-5:], ["-B", "-m", "chain_llm.manifest", "take", "/volume"])

    def test_the_container_has_no_network_and_cannot_write(self):
        run = self.run_call(self.call("take", "present")[1])
        for flags in (["--network", "none"], ["--read-only"], ["--user", "0"], ["--cap-drop", "ALL"],
                      ["--cap-add", "DAC_READ_SEARCH"]):
            position = run.index(flags[0])
            self.assertEqual(run[position:position + len(flags)], flags)
        self.assertEqual([item for item in run if item.endswith(":ro")].__len__(),
                         [item for item in run if ":/" in item].__len__())

    def test_check_mounts_a_saved_manifest_whose_name_has_a_space(self):
        done, calls = self.call("check", "present", "saved manifest")
        self.assertEqual(done.returncode, 0)
        run = self.run_call(calls)
        self.assertIn(f"{self.saved}:/manifest:ro", run)
        self.assertEqual(run[-6:], ["-B", "-m", "chain_llm.manifest", "check", "/volume", "/manifest"])

    def test_the_exit_status_of_the_run_is_the_script_s(self):
        for status in ("1", "2", "125"):
            self.assertEqual(self.call("check", "present", str(self.saved), RUN_EXIT=status)[0].returncode,
                             int(status))

    def test_wrong_arguments_run_nothing(self):
        for arguments in ((), ("take",), ("take", "present", "extra"), ("check", "present"),
                          ("check", "present", "a", "b"), ("remove", "present"), ("", "present")):
            done, calls = self.call(*arguments)
            self.assertEqual((done.returncode, done.stdout, calls), (2, "", []), arguments)

    def test_a_missing_volume_image_or_manifest_runs_nothing(self):
        for arguments, extra in ((("take", "absent"), {}), (("take", "present"), {"NO_IMAGE": "1"}),
                                 (("check", "present", "no such file"), {})):
            if self.log.exists():
                self.log.unlink()
            done, calls = self.call(*arguments, **extra)
            self.assertEqual((done.returncode, done.stdout), (2, ""), arguments)
            self.assertFalse([call for call in calls if call[:1] == ["run"]], arguments)

    def test_a_volume_name_that_looks_like_an_option_or_a_path_is_refused(self):
        for name in ("--privileged", "/etc", "../x", "a:b", "a b", ""):
            done, calls = self.call("take", name, ANY_VOLUME="1")
            self.assertEqual(done.returncode, 2, name)
            self.assertEqual(calls, [], name)

    def test_an_ordinary_volume_name_with_dots_dashes_and_underscores_is_accepted(self):
        done, calls = self.call("take", "if-rehearsal_boot-data.1", ANY_VOLUME="1")
        self.assertEqual(done.returncode, 0)
        self.assertIn("if-rehearsal_boot-data.1:/volume:ro", self.run_call(calls))


if __name__ == "__main__":
    unittest.main()
