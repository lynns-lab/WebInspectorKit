import importlib.util
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


spec = importlib.util.spec_from_file_location(
    "runtime_tests", Path(__file__).resolve().parents[1] / "runtime-tests.py"
)
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)

IPHONE_DUO = "com.apple.CoreSimulator.SimDeviceType.iPhone-Duo"


def runtime(version, *, available=True, platform="iOS", identifier=None):
    return {
        "version": version,
        "identifier": identifier or f"com.apple.CoreSimulator.SimRuntime.{platform}-{version.replace('.', '-')}",
        "isAvailable": available,
        "supportedDeviceTypes": [{"identifier": "phone", "productFamily": "iPhone"}],
    }


class RuntimeSelectionTests(unittest.TestCase):
    def test_resolution_creates_an_isolated_non_duo_iphone_for_the_exact_runtime(self):
        installed = runtime("26.4.1", identifier="com.apple.CoreSimulator.SimRuntime.iOS-26-4")
        installed.update({
            "buildversion": "test-build",
            "supportedDeviceTypes": [
                {"identifier": "tablet", "productFamily": "iPad"},
                {"identifier": IPHONE_DUO, "productFamily": "iPhone"},
                {"identifier": "phone", "productFamily": "iPhone"},
            ],
        })
        with patch.dict(os.environ, XCODE_RUNNER_SIMULATOR_TEMPLATES=""), \
                patch.object(runner, "simctl", return_value="fresh-udid\n") as simctl:
            self.assertEqual(runner.select_device(installed, reuse_simulators=False), ("fresh-udid", True))
        self.assertEqual(simctl.call_args_list[-1].args,
                         ("create", "WebInspectorKit CI", "phone", installed["identifier"]))

    def test_reuse_selects_only_an_available_shutdown_non_duo_iphone_for_the_exact_runtime(self):
        installed = runtime("26.4.1")
        installed["supportedDeviceTypes"] = [
            {"identifier": "tablet", "productFamily": "iPad"},
            {"identifier": IPHONE_DUO, "productFamily": "iPhone"},
            {"identifier": "phone", "productFamily": "iPhone"},
        ]
        devices = {
            runtime("26.4")["identifier"]: [
                {"udid": "wrong-runtime", "state": "Shutdown", "isAvailable": True,
                 "deviceTypeIdentifier": "phone"},
            ],
            installed["identifier"]: [
                {"udid": "running", "state": "Booted", "isAvailable": True,
                 "deviceTypeIdentifier": "phone"},
                {"udid": "unavailable", "state": "Shutdown", "isAvailable": False,
                 "deviceTypeIdentifier": "phone"},
                {"udid": "ipad", "state": "Shutdown", "isAvailable": True,
                 "deviceTypeIdentifier": "tablet"},
                {"udid": "iphone-duo", "state": "Shutdown", "isAvailable": True,
                 "deviceTypeIdentifier": IPHONE_DUO},
                {"udid": "borrowed", "state": "Shutdown", "isAvailable": True,
                 "deviceTypeIdentifier": "phone"},
            ],
        }
        self.assertEqual(runner.reusable_device(installed, devices), "borrowed")
        self.assertIsNone(runner.reusable_device(installed, {}))

    def test_inventory_preserves_supported_minor_and_patch_versions(self):
        installed = [runtime(version) for version in (
            "27.2", "18.6", "26.4.1", "18.4", "26.2", "27.0",
            "26.0", "26.0.1", "26.0.2", "26.1", "26.1.1",
        )]
        self.assertEqual(
            [item["version"] for item in runner.supported_runtimes(installed)],
            ["18.4", "18.6", "26.1", "26.1.1", "26.2", "26.4.1", "27.0", "27.2"],
        )

    def test_deployment_floor_unavailable_runtimes_other_platforms_and_duo_only_runtimes(self):
        duo = {"identifier": IPHONE_DUO, "productFamily": "iPhone"}
        installed = [runtime("18.3.1"), runtime("18.4"), runtime("26.0", available=False),
                     runtime("26.0", platform="tvOS"), runtime("27.1")]
        installed[1]["supportedDeviceTypes"].insert(0, duo)
        installed[4]["supportedDeviceTypes"] = [duo]
        self.assertEqual(runner.supported_runtimes(installed), [installed[1]])

    def test_runtime_identifier_is_preserved_when_version_contains_a_patch(self):
        installed = [runtime("26.4.1", identifier="com.apple.CoreSimulator.SimRuntime.iOS-26-4")]
        jobs = runner.test_cases(runner.supported_runtimes(installed), "26.6.2", "native")
        self.assertEqual(jobs[0], {"runtime": installed[0]["identifier"], "version": "26.4.1",
                                   "platform": "iOS", "suite": "native"})

    def test_each_suite_selects_the_latest_available_runtime_per_major(self):
        installed = [runtime(version) for version in (
            "27.2", "18.4", "26.9", "27.0", "18.6", "26.10.1", "26.10.2", "27.10",
        )]
        for suite in ("native", "workspace", "all"):
            with self.subTest(suite=suite):
                jobs = runner.test_cases(installed, "26.6.2", suite)
                self.assertEqual([(job["platform"], job["version"], job["suite"]) for job in jobs], [
                    ("iOS", "18.6", suite), ("iOS", "26.10.2", suite), ("iOS", "27.10", suite),
                    ("macOS", "26.6.2", suite),
                ])
                self.assertEqual(jobs, runner.test_cases(list(reversed(installed)), "26.6.2", suite))

    def test_selection_does_not_depend_on_a_specific_current_major(self):
        installed = [runtime(version) for version in ("27.0", "27.2", "28.0", "28.1")]
        jobs = runner.test_cases(installed, "27.1", "all", platform="iOS")
        self.assertEqual([job["version"] for job in jobs], ["27.2", "28.1"])

    def test_platform_filter_preserves_every_selected_ios_runtime(self):
        installed = [runtime(version) for version in ("18.4", "18.6", "27.0", "27.1")]
        for suite in ("native", "workspace", "all"):
            with self.subTest(suite=suite):
                cases = runner.test_cases(installed, "27.1", suite)
                ios = runner.test_cases(installed, "27.1", suite, platform="iOS")
                self.assertEqual(ios, [case for case in cases if case["platform"] == "iOS"])
        self.assertEqual(runner.test_cases([], "27.1", "workspace", platform="macOS"),
                         [{"runtime": "", "version": "27.1", "platform": "macOS", "suite": "workspace"}])


class RuntimeExecutionTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        for platform in ("iOS", "macOS"):
            products = self.root / f"build-{platform}" / "Build/Products"
            products.mkdir(parents=True)
            (products / "tests.xctestrun").touch()
        self.runtimes = [runtime("18.6"), runtime("27.0")]
        self.commands = []
        self.output = io.StringIO()
        self.summary = self.root / "summary.md"
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(contextlib.redirect_stdout(self.output))
        stack.enter_context(patch.dict(os.environ, GITHUB_STEP_SUMMARY=str(self.summary),
                                      XCODE_RUNNER_SIMULATOR_TEMPLATES=""))
        stack.enter_context(patch.object(runner, "simctl", side_effect=["first-device", "second-device"]))

    def use_single_runtime(self):
        self.runtimes = [runtime("27.0")]
        return self.runtimes[0]

    def execute(self, suite, fail=None, *, platform=None,
                reuse_simulators=False):
        def run(command, **options):
            self.commands.append((command, options))
            if fail:
                fail(command, **options)
            return subprocess.CompletedProcess(command, 0)
        with patch.object(runner.subprocess, "run", side_effect=run):
            return runner.run_tests(self.runtimes, "27.0", self.root, suite,
                                    platform=platform,
                                    reuse_simulators=reuse_simulators)

    def test_workspace_excludes_low_level_suite_on_each_runtime(self):
        def require_existing_result_stream(command, **options):
            if "xcodebuild" in command:
                self.assertIn("-verbose", command)
                self.assertTrue(Path(command[command.index("-resultStreamPath") + 1]).is_file())
        self.assertEqual(self.execute("workspace", require_existing_result_stream), 0)
        commands = [command for command, _ in self.commands if "xcodebuild" in command]
        self.assertEqual(len(commands), 3)
        for command in commands[:2]:
            self.assertIn("-skip-testing:WebInspectorNativeBridgeTests", command)
        self.assertIn("-only-testing:WebInspectorConsumerContractTests", commands[2])
        self.assertNotIn("-only-testing:WebInspectorNativeBridgeTests", commands[2])

    def test_combined_build_runs_both_suites_on_each_ios_major_and_macos(self):
        self.runtimes.extend([runtime("26.5"), runtime("18.4")])
        with patch.object(runner, "simctl", side_effect=["oldest", "middle", "latest"]):
            self.assertEqual(self.execute("all"), 0)
        tests = [command for command, _ in self.commands if "xcodebuild" in command]
        self.assertEqual(len(tests), 4)
        selections = [[arg for arg in command if arg.startswith(("-only-testing:", "-skip-testing:"))]
                      for command in tests]
        native = "-only-testing:WebInspectorNativeBridgeTests"
        self.assertEqual(selections[:3], [[], [], []])
        self.assertCountEqual(selections[3], [
            native, "-only-testing:WebInspectorDataKitImportOnlyContractTests",
            "-only-testing:WebInspectorConsumerContractTests",
        ])
        self.assertEqual(len({command[command.index("-xctestrun") + 1] for command in tests}), 2)
        self.assertIn("| iOS 18.6 / all | Passed |", self.summary.read_text())
        self.assertIn("| iOS 26.5 / all | Passed |", self.summary.read_text())
        self.assertIn("| iOS 27.0 / all | Passed |", self.summary.read_text())

    def test_native_skips_older_minors_and_cleans_each_selected_device(self):
        self.runtimes.insert(0, runtime("18.4"))
        self.assertEqual(self.execute("native"), 0)
        commands = [command for command, _ in self.commands]
        tests = [command for command in commands if "xcodebuild" in command]
        self.assertEqual(len(tests), 3)
        self.assertTrue(all("-only-testing:WebInspectorNativeBridgeTests" in command for command in tests))
        for device in ("first-device", "second-device"):
            self.assertIn(["xcrun", "simctl", "delete", device], commands)
        self.assertNotIn("| iOS 18.4 / native |", self.summary.read_text())
        self.assertIn("| iOS 18.6 / native | Passed |", self.summary.read_text())

    def test_command_line_passes_platform_to_execution(self):
        arguments = ["runtime-tests.py", str(self.root), "--suite", "native",
                     "--platform", "iOS"]
        with patch.object(sys, "argv", arguments), \
                patch.object(runner, "simctl", return_value=json.dumps({"runtimes": self.runtimes})), \
                patch.object(runner.subprocess, "check_output", return_value="27.0\n"), \
                patch.object(runner, "run_tests", return_value=0) as execute:
            self.assertEqual(runner.main(), 0)
        execute.assert_called_once_with(self.runtimes, "27.0", self.root, "native",
                                        platform="iOS", reuse_simulators=False)

    def test_ios_job_runs_only_the_latest_installed_runtime_in_its_major(self):
        self.runtimes.extend([runtime("26.2"), runtime("26.10"), runtime("18.4")])
        arguments = ["runtime-tests.py", str(self.root), "--suite", "all",
                     "--platform", "iOS", "--ios-major", "26"]
        with patch.object(sys, "argv", arguments), \
                patch.object(runner, "simctl", side_effect=[json.dumps({"runtimes": self.runtimes}), "phone"]), \
                patch.object(runner.subprocess, "check_output", return_value="27.0\n"), \
                patch.object(runner.subprocess, "run") as run:
            self.assertEqual(runner.main(), 0)
        tests = [call.args[0] for call in run.call_args_list if "xcodebuild" in call.args[0]]
        self.assertEqual(len(tests), 1)
        self.assertIn("| iOS 26.10 / all | Passed |", self.summary.read_text())

    def test_ios_job_fails_if_only_other_majors_are_available(self):
        arguments = ["runtime-tests.py", str(self.root), "--suite", "all",
                     "--platform", "iOS", "--ios-major", "26"]
        with patch.object(sys, "argv", arguments), \
                patch.object(runner, "simctl", return_value=json.dumps({"runtimes": self.runtimes})), \
                self.assertRaisesRegex(ValueError, "iOS 26"):
            runner.main()

    def test_macos_command_line_does_not_require_or_access_simulators(self):
        arguments = ["runtime-tests.py", str(self.root), "--suite", "native",
                     "--platform", "macOS", "--reuse-simulators"]
        with patch.object(sys, "argv", arguments), \
                patch.object(runner, "simctl") as simctl, \
                patch.object(runner.subprocess, "check_output", return_value="27.0\n"), \
                patch.object(runner, "run_tests", return_value=0) as execute:
            self.assertEqual(runner.main(), 0)
        simctl.assert_not_called()
        execute.assert_called_once_with([], "27.0", self.root, "native",
                                        platform="macOS", reuse_simulators=True)

    def test_clean_templates_take_precedence_over_reusing_shutdown_devices(self):
        installed = self.use_single_runtime()
        borrowed = {"udid": "borrowed", "state": "Shutdown", "isAvailable": True,
                    "deviceTypeIdentifier": "phone"}
        devices = json.dumps({"devices": {installed["identifier"]: [borrowed]}})
        with patch.dict(os.environ, XCODE_RUNNER_SIMULATOR_TEMPLATES="/templates"), \
                patch.object(runner, "simctl", return_value=devices), \
                patch.object(runner.subprocess, "check_output", return_value="owned\n") as create:
            self.assertEqual(self.execute("workspace", platform="iOS", reuse_simulators=True), 0)
        create.assert_called_once_with(
            ["/Applications/XcodeHomeRunner.app/Contents/Helpers/xcode-runner", "pool", "create-simulator",
             "WebInspectorKit CI", "phone", installed["identifier"]], text=True, timeout=60)
        commands = [command for command, _ in self.commands]
        self.assertIn(["xcrun", "simctl", "delete", "owned"], commands)
        self.assertIn("platform=iOS Simulator,id=owned", next(cmd for cmd in commands if "xcodebuild" in cmd))

    def test_reused_device_is_shut_down_without_being_deleted(self):
        device = {"udid": "borrowed", "state": "Shutdown", "isAvailable": True,
                  "deviceTypeIdentifier": "phone"}
        installed = self.use_single_runtime()
        before = json.dumps({"devices": {installed["identifier"]: [device]}})
        after = json.dumps({"devices": {installed["identifier"]: [dict(device, state="Booted")]}})
        with patch.object(runner, "simctl", side_effect=[before, after]) as simctl:
            self.assertEqual(self.execute("workspace", platform="iOS", reuse_simulators=True), 0)
        commands = [command for command, _ in self.commands]
        self.assertIn(["xcrun", "simctl", "shutdown", "borrowed"], commands)
        self.assertFalse(any("delete" in command for command in commands))
        tests = [command for command in commands if "xcodebuild" in command]
        self.assertEqual(len(tests), 1)
        self.assertIn("platform=iOS Simulator,id=borrowed", tests[0])
        self.assertTrue(all(call.args == ("list", "devices", "available", "--json")
                            for call in simctl.call_args_list))

    def test_reuse_falls_back_to_creation_without_touching_a_running_device_or_iphone_duo(self):
        installed = self.use_single_runtime()
        installed["supportedDeviceTypes"] = [{"identifier": IPHONE_DUO, "productFamily": "iPhone"},
                                             {"identifier": "phone", "productFamily": "iPhone"}]
        devices = json.dumps({"devices": {installed["identifier"]: [
            {"udid": "unrelated", "state": "Booted", "isAvailable": True,
             "deviceTypeIdentifier": "phone"},
            {"udid": "iphone-duo", "state": "Shutdown", "isAvailable": True,
             "deviceTypeIdentifier": IPHONE_DUO},
        ]}})
        with patch.object(runner, "simctl", side_effect=[devices, "fresh-device\n"]):
            self.assertEqual(self.execute("workspace", platform="iOS", reuse_simulators=True), 0)
        commands = [command for command, _ in self.commands]
        self.assertIn(["xcrun", "simctl", "delete", "fresh-device"], commands)
        self.assertFalse(any("unrelated" in str(command) for command in commands))
        self.assertFalse(any("iphone-duo" in command for command in commands))
        self.assertFalse(any("shutdown" in command for command in commands))

    def test_borrowed_boot_failure_still_cleans_up_and_runs_remaining_platform(self):
        installed = self.use_single_runtime()
        device = {"udid": "borrowed", "state": "Shutdown", "isAvailable": True,
                  "deviceTypeIdentifier": "phone"}
        before = json.dumps({"devices": {installed["identifier"]: [device]}})
        after = json.dumps({"devices": {installed["identifier"]: [dict(device, state="Booting")]}})
        def fail(command, **options):
            if command == ["xcrun", "simctl", "bootstatus", "borrowed", "-b"]:
                raise subprocess.TimeoutExpired(command, options["timeout"])
        with patch.object(runner, "simctl", side_effect=[before, after]):
            self.assertEqual(self.execute("workspace", fail, reuse_simulators=True), 1)
        commands = [command for command, _ in self.commands]
        self.assertIn(["xcrun", "simctl", "shutdown", "borrowed"], commands)
        self.assertEqual(sum("xcodebuild" in command for command in commands), 1)
        self.assertIn("| iOS 27.0 / workspace | Failed |", self.summary.read_text())
        self.assertIn("| macOS 27.0 / workspace | Passed |", self.summary.read_text())

    def test_failed_shutdown_requires_confirmation_for_the_borrowed_simulator(self):
        borrowed = {"udid": "borrowed", "state": "Booted"}
        stopped = dict(borrowed, state="Shutdown")
        unrelated = dict(stopped, udid="other")
        def devices(*items):
            return json.dumps({"devices": {"runtime": list(items)}})
        error = subprocess.CalledProcessError(149, ["xcrun", "simctl", "shutdown", "borrowed"])
        with patch.object(runner, "run_logged", side_effect=error):
            with patch.object(runner, "simctl", side_effect=[devices(borrowed), devices(stopped)]):
                runner.cleanup_device("borrowed", "runtime", False, self.root / "cleanup.log")
            for remaining in (devices(borrowed, unrelated), devices(unrelated)):
                with patch.object(runner, "simctl", side_effect=[devices(borrowed), remaining]):
                    with self.assertRaises(subprocess.CalledProcessError):
                        runner.cleanup_device("borrowed", "runtime", False, self.root / "cleanup.log")

    def test_watchdog_shutdown_does_not_cause_a_second_cleanup_failure(self):
        installed = self.use_single_runtime()
        devices = json.dumps({"devices": {installed["identifier"]: [
            {"udid": "borrowed", "state": "Shutdown", "isAvailable": True,
             "deviceTypeIdentifier": "phone"},
        ]}})
        def fail(command, **options):
            if "xcodebuild" in command:
                raise subprocess.CalledProcessError(70, command)
        with patch.object(runner, "simctl", side_effect=[devices, devices]):
            self.assertEqual(self.execute("workspace", fail, platform="iOS", reuse_simulators=True), 1)
        self.assertFalse(any("shutdown" in command for command, _ in self.commands))
        self.assertNotIn("cleanup:", self.output.getvalue())

    def test_test_failure_continues_with_remaining_runtimes_and_cleans_devices(self):
        def fail(command, **options):
            if "platform=iOS Simulator,id=first-device" in command:
                raise subprocess.CalledProcessError(65, command)
        self.assertEqual(self.execute("native", fail), 1)
        commands = [command for command, _ in self.commands]
        tests = [command for command in commands if "xcodebuild" in command]
        self.assertEqual(len(tests), 3)
        self.assertTrue(all("-only-testing:WebInspectorNativeBridgeTests" in command for command in tests))
        self.assertLess(commands.index(["xcrun", "simctl", "delete", "first-device"]), commands.index(tests[1]))
        self.assertLess(commands.index(["xcrun", "simctl", "delete", "second-device"]), commands.index(tests[2]))
        self.assertIn("| iOS 18.6 / native | Failed |", self.summary.read_text())
        self.assertIn("| macOS 27.0 / native | Passed |", self.summary.read_text())
        paths = [command[command.index("-resultBundlePath") + 1] for command in tests]
        self.assertEqual(len(set(paths)), 3)
        environments = [options["env"]["WATCHDOG_SIMULATOR_UDID"]
                        for command, options in self.commands if "xcodebuild" in command]
        self.assertEqual(environments, ["first-device", "second-device", ""])
        diagnostics = [options["env"]["WATCHDOG_DIAGNOSTICS_DIR"]
                       for command, options in self.commands if "xcodebuild" in command]
        self.assertEqual(diagnostics, [str(self.root / "runtime-tests" / case / "startup")
                                      for case in ("iOS-18.6", "iOS-27.0", "macOS-27.0")])

    def test_slow_initial_migration_still_runs_tests_and_cleans_devices(self):
        def slow_boot(command, **options):
            if command[:3] == ["xcrun", "simctl", "bootstatus"]:
                if options["timeout"] < 240:
                    raise subprocess.TimeoutExpired(command, options["timeout"])
        self.assertEqual(self.execute("native", slow_boot), 0)
        commands = [command for command, _ in self.commands]
        self.assertEqual(sum("xcodebuild" in command for command in commands), 3)
        for device in ("first-device", "second-device"):
            self.assertIn(["xcrun", "simctl", "delete", device], commands)
        self.assertIn("| iOS 18.6 / native | Passed |", self.summary.read_text())
        self.assertIn("| iOS 27.0 / native | Passed |", self.summary.read_text())

    def test_boot_timeout_cleans_device_and_does_not_block_later_tests(self):
        def fail(command, **options):
            if command == ["xcrun", "simctl", "bootstatus", "first-device", "-b"]:
                self.assertLessEqual(options["timeout"], 300)
                raise subprocess.TimeoutExpired(command, options["timeout"])
        self.assertEqual(self.execute("native", fail), 1)
        commands = [command for command, _ in self.commands]
        self.assertIn(["xcrun", "simctl", "delete", "first-device"], commands)
        self.assertEqual(sum("xcodebuild" in command for command in commands), 2)
        self.assertIn("| iOS 18.6 / native | Failed |", self.summary.read_text())
        self.assertIn("| iOS 27.0 / native | Passed |", self.summary.read_text())

    def test_cleanup_failure_is_reported_without_hiding_test_failure(self):
        def fail(command, **options):
            if "platform=iOS Simulator,id=first-device" in command:
                raise subprocess.CalledProcessError(65, command)
            if command == ["xcrun", "simctl", "delete", "first-device"]:
                raise subprocess.TimeoutExpired(command, 30)
        self.assertEqual(self.execute("native", fail), 1)
        self.assertIn("::error::iOS 18.6 / native:", self.output.getvalue())
        self.assertIn("::error::iOS 18.6 / native cleanup:", self.output.getvalue())
        self.assertEqual(sum("xcodebuild" in command for command, _ in self.commands), 3)

        # The later runtime completed cleanup. The workflow must recover just the first.
        arguments = ["runtime-tests.py", str(self.root), "--suite", "native",
                     "--cleanup-simulator"]
        with patch.object(sys, "argv", arguments), patch.object(runner, "run_logged") as cleanup:
            self.assertEqual(runner.main(), 0)
            self.assertEqual(runner.main(), 0)
        cleanup.assert_called_once()
        self.assertEqual(cleanup.call_args.args, (
            ["xcrun", "simctl", "delete", "first-device"],
            self.root / "runtime-tests/iOS-18.6/cleanup-retry.log",
        ))


if __name__ == "__main__":
    unittest.main()
