"""Flutter and React Native apps on a device, and Maestro flows as the regression suite."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest import mock

from mobile_harness import cli, proc
from mobile_harness.core import device_session, flow
from mobile_harness.core.tasks import State
from mobile_harness.platforms import app_device, maestro
from mobile_harness.platforms.flutter.project import Sdk
from mobile_harness.platforms.results import DeviceTarget, Installed

from . import test_device_test as device_tests
from .helpers import TempHomeTestCase

ANDROID = DeviceTarget("android", "emulator-5554", "Pixel 8", Path("/tmp/x.lock"))
IOS = DeviceTarget("ios", "UDID-1", "iPhone 17", Path("/tmp/y.lock"))
GRADLE_KTS = (
    'android {\n    namespace = "com.shop.ns"\n'
    '    defaultConfig {\n        applicationId = "com.shop.app"\n    }\n}\n'
)
GRADLE = (
    "android {\n    namespace 'com.rn.ns'\n"
    '    defaultConfig {\n        applicationId "com.rn.app"\n    }\n}\n'
)
FLOW = "appId: com.shop.app\n---\n- launchApp\n- runFlow: login.yaml\n- assertVisible: Cart\n"
LOGIN = "appId: com.shop.app\n---\n- tapOn: Email\n- inputText: ${MAESTRO_MH_USERNAME}\n"
JUNIT = """<?xml version='1.0' encoding='UTF-8'?>
<testsuites>
  <testsuite name="Test Suite" device="emulator-5554" tests="2" failures="1" time="9.1">
    <testcase id="cart" name="cart" classname="cart" file=".maestro/cart.yaml"
      time="4.0" status="SUCCESS"/>
    <testcase id="pay" name="pay" classname="pay" file=".maestro/pay.yaml"
      time="5.1" status="ERROR">
      <failure>Element not found: Text matching regex: Pay   with s3cret-pass</failure>
    </testcase>
  </testsuite>
</testsuites>
"""


def write(root: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def result(stdout: str = "", code: int = 0, stderr: str = "") -> proc.Result:
    return proc.Result([], code, stdout, stderr, 0.1)


class FakeTools:
    """flutter, gradlew, adb, xcrun and maestro, scripted; records every command."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.calls: list[list[str]] = []
        self.envs: list[dict[str, str]] = []
        self.junit = JUNIT
        self.fail: set[str] = set()

    def __call__(self, argv: list[str], **kw: Any) -> proc.Result:
        self.calls.append(argv)
        self.envs.append(kw.get("env") or {})
        name = Path(argv[0]).stem
        if name in self.fail:
            return result("", 1, f"{name} failed: boom")
        if name == "flutter" and argv[1:3] == ["build", "apk"]:
            write(self.root, {"build/app/outputs/flutter-apk/app-debug.apk": "apk"})
        elif name == "gradlew":
            mode = argv[-1].removeprefix("app:assemble").lower()
            write(self.root, {f"android/app/build/outputs/apk/{mode}/app-{mode}.apk": "apk"})
        elif name == "maestro":
            out = argv[argv.index("--output") + 1]
            Path(out).write_text(self.junit, encoding="utf-8")
            return result("", 1 if "failure" in self.junit else 0)
        return result("Success")

    def names(self) -> list[str]:
        return [" ".join([Path(a[0]).stem, *a[1:3]]) for a in self.calls]


class AppDeviceTests(TempHomeTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.root = (self.tmp / "app").resolve()
        self.fake = FakeTools(self.root)
        patchers = [
            mock.patch.object(app_device.proc, "run", side_effect=self.fake),
            mock.patch.object(app_device.android_device, "adb_path", return_value="adb"),
        ]
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)

    def flutter(self) -> None:
        write(
            self.root,
            {
                "pubspec.yaml": "name: shop\ndependencies:\n  flutter:\n    sdk: flutter\n",
                "android/app/build.gradle.kts": GRADLE_KTS,
                "ios/Runner/AppDelegate.swift": "class AppDelegate {}\n",
            },
        )

    def react_native(self, *, expo: bool = False, prebuilt: bool = True) -> None:
        deps = {"react-native": "0.82.1", **({"expo": "~54.0.0"} if expo else {})}
        write(self.root, {"package.json": json.dumps({"dependencies": deps})})
        if prebuilt:
            write(
                self.root,
                {
                    "android/app/build.gradle": GRADLE,
                    "android/gradlew": "",
                    "android/gradlew.bat": "",
                },
            )

    def test_kinds_platforms_and_ids(self) -> None:
        self.assertEqual(app_device.kind(["flutter"]), "flutter")
        self.assertEqual(app_device.kind({"react-native"}), "react-native")
        self.assertEqual(app_device.kind(["android"]), "")
        self.flutter()
        self.assertEqual(app_device.platforms(self.root, "flutter"), ["android", "ios"])
        self.assertEqual(app_device.android_app_id(self.root), "com.shop.app")
        write(
            self.root, {"android/app/build.gradle.kts": 'android { namespace = "com.only.ns" }\n'}
        )
        self.assertEqual(app_device.android_app_id(self.root), "com.only.ns")

    def test_flutter_android_install(self) -> None:
        self.flutter()
        sdk = Sdk(["flutter"], ["dart"], "flutter on PATH")
        with mock.patch.object(app_device.flutter_project, "find_sdk", return_value=sdk):
            installed = app_device.install_android(self.root, "flutter", {}, ANDROID, timeout_s=60)
        self.assertTrue(installed.ok, installed.message)
        self.assertEqual(installed.app_id, "com.shop.app")
        self.assertEqual(self.fake.names(), ["flutter build apk", "adb -s emulator-5554"])
        apk = self.root / "build/app/outputs/flutter-apk/app-debug.apk"
        self.assertEqual(self.fake.calls[1][3:], ["install", "-r", str(apk)])
        self.assertEqual(self.fake.envs[0].get("FLUTTER_SUPPRESS_ANALYTICS"), "true")

    def test_react_native_release_and_debug(self) -> None:
        self.react_native()
        installed = app_device.install_android(self.root, "react-native", {}, ANDROID, timeout_s=60)
        self.assertTrue(installed.ok, installed.message)
        self.assertEqual(installed.app_id, "com.rn.app")
        self.assertEqual(self.fake.calls[0][-1], "app:assembleRelease")
        self.assertEqual(self.fake.envs[0].get("EXPO_NO_TELEMETRY"), "1")
        cfg = {"react_native": {"device_build": "debug"}}
        with mock.patch.object(app_device, "metro_running", return_value=False):
            missing = app_device.install_android(
                self.root, "react-native", cfg, ANDROID, timeout_s=60
            )
        self.assertFalse(missing.ok)
        self.assertIn("Metro is not running", missing.message)
        self.fake.calls.clear()
        with mock.patch.object(app_device, "metro_running", return_value=True):
            debug = app_device.install_android(
                self.root, "react-native", cfg, ANDROID, timeout_s=60
            )
        self.assertTrue(debug.ok, debug.message)
        self.assertEqual(self.fake.calls[0][-1], "app:assembleDebug")
        self.assertEqual(self.fake.calls[-1][3:], ["reverse", "tcp:8081", "tcp:8081"])

    def test_a_failed_release_build_explains_signing(self) -> None:
        self.react_native()
        self.fake.fail.add("gradlew")
        installed = app_device.install_android(self.root, "react-native", {}, ANDROID, timeout_s=60)
        self.assertFalse(installed.ok)
        self.assertIn("app:assembleRelease failed (gradlew failed: boom)", installed.message)
        self.assertIn("signing", installed.message)

    def test_expo_prebuild_has_nothing_to_build(self) -> None:
        self.react_native(expo=True, prebuilt=False)
        self.assertEqual(app_device.platforms(self.root, "react-native"), ["android", "ios"])
        installed = app_device.install_android(self.root, "react-native", {}, ANDROID, timeout_s=60)
        self.assertFalse(installed.ok)
        self.assertIn("npx expo prebuild", installed.message)
        self.assertEqual(self.fake.calls, [])

    def test_smoke_launch_uses_the_platform_device_code(self) -> None:
        self.flutter()
        seen: list[Any] = []

        def smoke_on(root: Path, target: DeviceTarget, cfg: dict[str, Any], install: Any) -> Any:
            seen.append(target)
            return "smoked"

        with (
            mock.patch.object(app_device, "choose_android", return_value=(ANDROID, "")),
            mock.patch.object(app_device.android_device, "smoke_on", side_effect=smoke_on),
        ):
            self.assertEqual(
                app_device.smoke_launch(self.root, "flutter", {}, timeout_s=60), "smoked"
            )
        self.assertEqual(seen, [ANDROID])
        with (
            mock.patch.object(app_device, "choose_android", return_value=(None, "no device")),
            mock.patch.object(app_device, "choose_ios", return_value=(None, "iOS needs a Mac")),
        ):
            skipped = app_device.smoke_launch(self.root, "flutter", {}, timeout_s=60)
        self.assertEqual(skipped.status, "SKIPPED")
        self.assertIn("android: no device; ios: iOS needs a Mac", skipped.message)


class MaestroTests(TempHomeTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.root = (self.tmp / "app").resolve()
        self.fake = FakeTools(self.root)
        write(
            self.root,
            {
                ".maestro/cart.yaml": FLOW,
                ".maestro/pay.yaml": FLOW,
                ".maestro/config.yaml": "flows:\n  - '*'\n",
                ".maestro/subflows/login.yaml": LOGIN,
            },
        )
        patchers = [
            mock.patch.object(maestro.proc, "run", side_effect=self.fake),
            mock.patch.object(maestro, "find", return_value="maestro"),
        ]
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_the_suite_and_its_report(self) -> None:
        self.assertEqual(maestro.suite(self.root), [".maestro/cart.yaml", ".maestro/pay.yaml"])
        account = maestro.testaccounts.TestAccount("qa", "qa@example.com")
        with (
            mock.patch.object(maestro.testaccounts, "load", return_value=[account]),
            mock.patch.object(maestro.testaccounts, "has_password", return_value=True),
            mock.patch.object(maestro.testaccounts, "password", return_value="s3cret-pass"),
        ):
            run = maestro.run_suite(self.root, "emulator-5554")
        self.assertEqual(run.status, "FAIL")
        self.assertEqual(
            [(f.name, f.status) for f in run.flows], [("cart", "PASS"), ("pay", "FAIL")]
        )
        self.assertIn("1 of 2 Maestro flow(s) failed (logged in as test account qa)", run.message)
        self.assertNotIn("s3cret-pass", run.message, "the password is scrubbed")
        [argv] = self.fake.calls
        self.assertEqual(argv[:4], ["maestro", "test", "--device", "emulator-5554"])
        self.assertEqual(argv[-1], ".maestro")
        self.assertNotIn("s3cret-pass", " ".join(argv), "never on the command line")
        env = self.fake.envs[0]
        self.assertEqual(env[maestro.PASSWORD_VAR], "s3cret-pass")
        self.assertEqual(env[maestro.USER_VAR], "qa@example.com")
        self.assertEqual(env["MAESTRO_CLI_NO_ANALYTICS"], "1")

    def test_passing_missing_and_empty(self) -> None:
        self.fake.junit = JUNIT.replace('status="ERROR"', 'status="SUCCESS"').replace(
            "<failure>Element not found: Text matching regex: Pay   with s3cret-pass</failure>", ""
        )
        run = maestro.run_suite(self.root, "emulator-5554")
        self.assertEqual(run.status, "PASS", run.message)
        self.assertEqual(run.message, "Regression: all 2 Maestro flow(s) passed.")
        with mock.patch.object(maestro, "find", return_value=None):
            self.assertEqual(maestro.run_suite(self.root, "x").status, "ENVIRONMENT")
        (self.root / ".maestro/cart.yaml").unlink()
        (self.root / ".maestro/pay.yaml").unlink()
        self.assertEqual(maestro.run_suite(self.root, "x").status, "SKIPPED")

    def test_proposed_flows_are_checked_and_kept(self) -> None:
        evidence = self.tmp / "evidence"
        write(
            evidence,
            {
                "ac1.yaml": FLOW,
                "login.yaml": LOGIN,
                "leak.yaml": "appId: x\n---\n- inputText: s3cret-pass\n",
                "notes.txt": "hello",
                "plain.yaml": "just: yaml\n",
            },
        )
        keep = self.root / ".mobile-harness/tasks/active/001/flows"
        names = ["ac1.yaml", "login.yaml", "leak.yaml", "notes.txt", "plain.yaml", "/etc/passwd"]
        kept, rejected = maestro.collect_flows(names, evidence, keep, self.root, ["s3cret-pass"])
        self.assertEqual(
            kept,
            [
                ".mobile-harness/tasks/active/001/flows/ac1.yaml",
                ".mobile-harness/tasks/active/001/flows/login.yaml",
            ],
        )
        self.assertEqual(
            [r.split(":")[0] for r in rejected],
            ["leak.yaml", "notes.txt", "plain.yaml", "/etc/passwd"],
        )
        self.assertIn("contains a password", rejected[0])
        (self.root / ".maestro/subflows/login.yaml").unlink()
        added = maestro.keep_flows(self.root, sorted(keep.iterdir()), "001")
        self.assertEqual(added, [".maestro/001-ac1.yaml", ".maestro/subflows/login.yaml"])
        text = (self.root / ".maestro/001-ac1.yaml").read_text(encoding="utf-8")
        self.assertIn("- runFlow: subflows/login.yaml", text)
        self.assertEqual(
            maestro.keep_flows(self.root, sorted(keep.iterdir()), "001"), [], "never overwrites"
        )


class DeviceTestMaestroTests(device_tests.DeviceFlowCase):
    def test_the_regression_runs_first_and_the_tester_proposes_flows(self) -> None:
        write(self.root, {".maestro/cart.yaml": FLOW})
        self.commit()
        self.finished()
        flow.request_device_test(self.harness())
        runs: list[str] = []

        def run_suite(root: Path, device_id: str, **_: Any) -> maestro.SuiteRun:
            runs.append(device_id)
            return maestro.SuiteRun(
                "FAIL",
                "Regression: 1 of 1 Maestro flow(s) failed. First: cart: Element not found",
                [maestro.FlowResult("cart", "FAIL", "Element not found")],
            )

        def tester(root: Path) -> dict[str, Any]:
            session = device_session.current(root)
            assert session is not None
            folder = Path(session.evidence)
            (folder / "cart.png").write_bytes(device_tests.PNG)
            (folder / "ac1.yaml").write_text(FLOW, encoding="utf-8")
            return {
                **device_tests.answer([str(folder / "cart.png")]),
                "flows": [str(folder / "ac1.yaml")],
            }

        self.team.tester.append(tester)
        with mock.patch.object(flow.maestro, "run_suite", side_effect=run_suite):
            outcome = flow.run_pipeline(self.harness())
        self.assertEqual(runs, ["emulator-5554"])
        self.assertIn("Device test (claude, Pixel 8 (emulator-5554)): FAIL", outcome.message)
        self.assertIn("1 of 1 Maestro flow(s) failed", outcome.message)
        self.assertIn("Maestro flows the tester wrote: ac1.yaml", outcome.message)
        [call] = [c for c in self.team.agent_calls if c.role == "tester"]
        self.assertIn("## Maestro flows", call.prompt)
        self.assertIn("The harness ran the saved Maestro flows first.", call.prompt)
        self.assertIn("appId: com.x.app", call.prompt)
        h = self.harness()
        task = h.store.require_active()
        self.assertEqual(task.state, State.REVIEW_READY)
        _, proposed = flow.proposed_flows(h)
        self.assertEqual([p.name for p in proposed], ["ac1.yaml"])
        with (
            mock.patch.object(cli.flow.Harness, "open", return_value=h),
            mock.patch("sys.stdout"),
        ):
            self.assertEqual(cli.main(["flows", "keep"]), 0)
        self.assertTrue((self.root / f".maestro/{task.id}-ac1.yaml").is_file())

    def test_no_regression_without_flows(self) -> None:
        self.finished()
        flow.request_device_test(self.harness())
        self.team.tester.append(self.scripted_tester("home.png"))
        with mock.patch.object(flow.maestro, "run_suite") as run_suite:
            self.assertTrue(flow.run_pipeline(self.harness()).ok)
        run_suite.assert_not_called()


class FlowPlatformTests(TempHomeTestCase):
    def test_a_flutter_app_can_be_device_tested(self) -> None:
        root = (self.tmp / "app").resolve()
        write(root, {"android/app/build.gradle": GRADLE, "ios/Runner/AppDelegate.swift": ""})
        harness = mock.Mock(root=root, cfg={}, platforms=lambda: ["flutter"])
        with (
            mock.patch.object(flow.android_project, "load", return_value=None),
            mock.patch.object(flow.ios_project, "load", return_value=None),
        ):
            self.assertEqual(flow.device_test_platforms(harness), ["android", "ios"])
        with mock.patch.object(flow.app_device, "choose", return_value=(ANDROID, "")):
            job, why = flow.device_job(harness, "android")
        assert job is not None, why
        self.assertEqual(job.target, ANDROID)
        installed = Installed(True, "ok", "com.rn.app")
        with mock.patch.object(flow.app_device, "install_app", return_value=installed) as install:
            self.assertIs(job.install(), installed)
        self.assertEqual(install.call_args.args[1:3], ("flutter", "android"))
