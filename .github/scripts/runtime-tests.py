#!/usr/bin/env python3
"""Test installed runtimes sequentially using this runner's local build products."""

import argparse
import json
import os
import subprocess
from pathlib import Path


def version_components(version):
    return tuple((list(map(int, version.split("."))) + [0, 0])[:3])


def phone_device_types(runtime):
    # iPhone Duo layout support is deferred, so CI uses only other iPhones.
    return [device_type["identifier"] for device_type in runtime["supportedDeviceTypes"]
            if device_type["productFamily"] == "iPhone"
            and device_type["identifier"] != "com.apple.CoreSimulator.SimDeviceType.iPhone-Duo"]


def supported_runtimes(runtimes):
    # CoreSimulator can retain older builds with the same runtime identifier.
    # A destination selects the installed runtime for that identifier.
    selected = {}
    for runtime in runtimes:
        if not runtime["identifier"].startswith("com.apple.CoreSimulator.SimRuntime.iOS-"):
            continue
        if not runtime.get("isAvailable", False):
            continue
        version = version_components(runtime["version"])
        if version < (18, 4, 0) or (26, 0, 0) <= version < (26, 1, 0):
            continue
        if not phone_device_types(runtime):
            continue
        selected[runtime["identifier"]] = runtime
    return sorted(selected.values(), key=lambda runtime: version_components(runtime["version"]))


def latest_runtimes_per_major(runtimes):
    latest = {}
    for runtime in runtimes:
        version = version_components(runtime["version"])
        major = version[0]
        if major not in latest or version > version_components(latest[major]["version"]):
            latest[major] = runtime
    return [latest[major] for major in sorted(latest)]


def test_cases(runtimes, macos_version, suite, *, platform=None):
    if platform == "macOS":
        runtimes = []
    else:
        runtimes = latest_runtimes_per_major(runtimes)
    cases = [
        {"runtime": runtime["identifier"], "version": runtime["version"], "platform": "iOS", "suite": suite}
        for runtime in runtimes
    ]
    if platform != "iOS":
        cases.append({"runtime": "", "version": macos_version, "platform": "macOS", "suite": suite})
    return cases


def simctl(*arguments):
    return subprocess.check_output(["xcrun", "simctl", *arguments], text=True, timeout=60)


def reusable_device(runtime, devices):
    phone_types = phone_device_types(runtime)
    return next((device["udid"] for device in devices.get(runtime["identifier"], [])
                 if device.get("isAvailable", False) and device["state"] == "Shutdown"
                 and device.get("deviceTypeIdentifier") in phone_types), None)


def select_device(runtime, reuse_simulators):
    templates = os.environ.get("XCODE_RUNNER_SIMULATOR_TEMPLATES")
    if reuse_simulators and not templates:
        devices = json.loads(simctl("list", "devices", "available", "--json"))["devices"]
        if udid := reusable_device(runtime, devices):
            return udid, False
    arguments = ("WebInspectorKit CI", phone_device_types(runtime)[0], runtime["identifier"])
    if templates:
        udid = subprocess.check_output(
            ["/Applications/XcodeHomeRunner.app/Contents/Helpers/xcode-runner", "pool", "create-simulator", *arguments],
            text=True, timeout=60)
    else:
        udid = simctl("create", *arguments)
    return udid.strip(), True


def device_state(udid, runtime):
    devices = json.loads(simctl("list", "devices", "available", "--json"))["devices"]
    return next((device["state"] for device in devices.get(runtime, []) if device["udid"] == udid), None)


def cleanup_device(udid, runtime, created, log_path):
    if created:
        run_logged(["xcrun", "simctl", "delete", udid], log_path, timeout=30)
    elif device_state(udid, runtime) not in (None, "Shutdown"):
        try:
            run_logged(["xcrun", "simctl", "shutdown", udid], log_path, timeout=30)
        except subprocess.CalledProcessError:
            # CoreSimulator can finish shutting down between the state check and the command.
            if device_state(udid, runtime) != "Shutdown":
                raise


def cleanup_simulators(build_root):
    passed = True
    for state_path in sorted((build_root / "runtime-tests").glob("iOS-*/simulator.json")):
        try:
            state = json.loads(state_path.read_text())
            cleanup_device(state["udid"], state["runtime"], state["created"],
                           state_path.with_name("cleanup-retry.log"))
            state_path.unlink()
        except (subprocess.SubprocessError, OSError, json.JSONDecodeError) as error:
            print(f"::error::{state_path.parent.name} cleanup: {error}", flush=True)
            passed = False
    return 0 if passed else 1


def test_selection(case):
    if case["suite"] == "native":
        return ["-only-testing:WebInspectorNativeBridgeTests"]
    if case["platform"] == "macOS":
        targets = ["WebInspectorDataKitImportOnlyContractTests", "WebInspectorConsumerContractTests"]
        if case["suite"] == "all":
            targets.append("WebInspectorNativeBridgeTests")
        return [f"-only-testing:{target}" for target in targets]
    if case["suite"] == "workspace":
        return ["-skip-testing:WebInspectorNativeBridgeTests"]
    return []


def run_logged(command, path, **options):
    print("Running:", " ".join(map(str, command)), flush=True)
    with subprocess.Popen(["tee", str(path)], stdin=subprocess.PIPE) as tee:
        try:
            subprocess.run(command, stdout=tee.stdin, stderr=subprocess.STDOUT, check=True, **options)
        finally:
            # A surviving child can hold the pipe open after the command exits.
            tee.stdin.close()
            try:
                log_status = tee.wait(timeout=2)
            except subprocess.TimeoutExpired:
                tee.kill()
                log_status = None
                print(f"::warning::Timed out draining {path.name} after the command exited.", flush=True)
    if log_status:
        raise subprocess.CalledProcessError(log_status, tee.args)


def run_tests(runtimes, macos_version, build_root, suite, *, platform=None, reuse_simulators=False):
    results = []
    for case in test_cases(runtimes, macos_version, suite, platform=platform):
        label = f"{case['platform']} {case['version']} / {case['suite']}"
        print(f"::group::{label}", flush=True)
        diagnostics = build_root / "runtime-tests" / f"{case['platform']}-{case['version']}"
        diagnostics.mkdir(parents=True, exist_ok=True)
        udid = None
        created_device = False
        state_path = diagnostics / "simulator.json"
        passed = True
        try:
            destination = "platform=macOS,arch=arm64"
            if case["platform"] == "iOS":
                runtime = next(runtime for runtime in runtimes if runtime["identifier"] == case["runtime"])
                udid, created_device = select_device(runtime, reuse_simulators)
                # A cancelled job can interrupt the finally block below.
                state_path.write_text(json.dumps({"udid": udid, "runtime": case["runtime"],
                                                  "created": created_device}))
                destination = f"platform=iOS Simulator,id={udid}"
                # Bound simulator startup so a failed boot does not block later tests.
                run_logged(["xcrun", "simctl", "bootstatus", udid, "-b"], diagnostics / "boot.log", timeout=300)
            products = build_root / f"build-{case['platform']}" / "Build/Products"
            xctestrun = next(products.glob("*.xctestrun"))
            result_stream = diagnostics / "result-stream.json"
            result_stream.touch()
            run_logged([
                "bash", str(Path(__file__).resolve().parents[2] / "Scripts/ci-xcodebuild-watchdog.sh"),
                "xcodebuild", "test-without-building", "-verbose",
                "-resultStreamPath", str(result_stream), "-xctestrun", str(xctestrun),
                "-destination", destination, *test_selection(case),
                "-parallel-testing-enabled", "NO",
                "-test-timeouts-enabled", "YES", "-default-test-execution-time-allowance", "30",
                "-maximum-test-execution-time-allowance", "60",
                "-resultBundlePath", str(diagnostics / "tests.xcresult"),
            ], diagnostics / "tests.log", env=dict(os.environ, WATCHDOG_SIMULATOR_UDID=udid or "",
                                                   WATCHDOG_DIAGNOSTICS_DIR=str(diagnostics / "startup")))
        except (subprocess.SubprocessError, OSError) as error:
            passed = False
            print(f"::error::{label}: {error}", flush=True)
        finally:
            if udid:
                try:
                    cleanup_device(udid, case["runtime"], created_device, diagnostics / "cleanup.log")
                    state_path.unlink(missing_ok=True)
                except (subprocess.SubprocessError, OSError) as error:
                    passed = False
                    print(f"::error::{label} cleanup: {error}", flush=True)
            results.append((label, passed))
            print("::endgroup::", flush=True)

    rows = [f"| {label} | {'Passed' if passed else 'Failed'} |" for label, passed in results]
    summary = "| Runtime / suite | Result |\n| --- | --- |\n" + "\n".join(rows) + "\n"
    print(summary, flush=True)
    if summary_path := os.environ.get("GITHUB_STEP_SUMMARY"):
        with Path(summary_path).open("a") as output:
            output.write(summary)
    return 0 if all(passed for _, passed in results) else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build_root", type=Path)
    parser.add_argument("--suite", choices=("native", "workspace", "all"), required=True)
    parser.add_argument("--platform", choices=("iOS", "macOS"),
                        help="Test only this platform's build products")
    parser.add_argument("--ios-major", help="Test only this installed iOS major version")
    parser.add_argument("--reuse-simulators", action="store_true",
                        help="Borrow available shutdown iPhones on runners without clean Simulator templates")
    parser.add_argument("--cleanup-simulator", action="store_true",
                        help="Clean up test simulators left by an interrupted run")
    args = parser.parse_args()

    if args.cleanup_simulator:
        return cleanup_simulators(args.build_root)

    runtimes = []
    if args.platform != "macOS":
        runtimes = supported_runtimes(json.loads(simctl("list", "runtimes", "--json"))["runtimes"])
        if args.ios_major:
            runtimes = [runtime for runtime in runtimes if runtime["version"].split(".")[0] == args.ios_major]
        if not runtimes:
            platform = f"iOS {args.ios_major}" if args.ios_major else "iOS"
            raise ValueError(f"No available {platform} runtime supported by CI is installed.")
    macos_version = subprocess.check_output(["sw_vers", "-productVersion"], text=True).strip()
    return run_tests(runtimes, macos_version, args.build_root, args.suite, platform=args.platform,
                     reuse_simulators=args.reuse_simulators)


if __name__ == "__main__":
    raise SystemExit(main())
