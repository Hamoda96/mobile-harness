"""Architecture profiles, the scan that finds the current pattern, and the setup question."""

from __future__ import annotations

import io
import os
from collections.abc import Iterator
from pathlib import Path
from unittest import mock

from mobile_harness import architecture, config
from mobile_harness.architecture import detect, profiles
from mobile_harness.cli import main
from mobile_harness.paths import ProjectPaths
from mobile_harness.rules import generator
from mobile_harness.scan import scan
from mobile_harness.setup.prompts import Prompter
from mobile_harness.setup.wizard import OWN_PATTERN, ask_architecture, setup_project
from mobile_harness.sources import Sources

from .helpers import TempHomeTestCase, make_repo

MVI_VM = """package com.x
@HiltViewModel
class {name}ViewModel @Inject constructor(private val repo: Repo) : ViewModel() {{
    private val _state = MutableStateFlow(UiState())
    fun onIntent(intent: {name}Intent) {{ }}
}}
"""
UDF_VM = """package com.x
class {name}ViewModel(private val repo: Repo) : ViewModel() {{
    val state: StateFlow<UiState> = repo.items.stateIn(viewModelScope, WhileSubscribed(), UiState())
    fun onRefresh() {{ }}
}}
"""
ANDROID_SETTINGS = 'include(":app")\n'
ANDROID_APP = 'plugins { id("com.android.application") }\n'


def write(root: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def android_project(root: Path, mvi: int, udf: int, extra: dict[str, str] | None = None) -> Path:
    files = {"settings.gradle.kts": ANDROID_SETTINGS, "app/build.gradle.kts": ANDROID_APP}
    for i in range(mvi):
        files[f"app/src/main/java/com/x/M{i}ViewModel.kt"] = MVI_VM.format(name=f"M{i}")
    for i in range(udf):
        files[f"app/src/main/java/com/x/U{i}ViewModel.kt"] = UDF_VM.format(name=f"U{i}")
    return write(root, {**files, **(extra or {})})


def scripted(answers: list[str]) -> tuple[Prompter, list[str]]:
    said: list[str] = []
    queue: Iterator[str] = iter(answers)
    return Prompter(ask=lambda _q: next(queue, ""), say=said.append), said


class ProfileTests(TempHomeTestCase):
    def test_every_profile_is_complete(self) -> None:
        loaded = profiles.all_profiles()
        self.assertEqual(len(loaded), 15)
        for platform in profiles.PLATFORMS:
            options = profiles.for_platform(platform)
            self.assertGreaterEqual(len(options), 2, platform)
            self.assertEqual(sum(p.recommended for p in options), 1, platform)
            self.assertEqual(len({p.id for p in options}), len(options), platform)
            self.assertEqual([p.order for p in options], sorted(p.order for p in options))
        for profile in loaded:
            with self.subTest(profile.key):
                self.assertIn(profile.platform, profiles.PLATFORMS)
                self.assertTrue(8 <= len(profile.rules()) <= 15, len(profile.rules()))
                self.assertTrue(profile.section("Folders"))
                self.assertTrue(profile.section("How the scan recognizes it"))
                self.assertTrue(profile.sources)
                self.assertTrue(all(url.startswith("https://") for url in profile.sources))
                self.assertRegex(profile.checked, r"^\d{4}-\d{2}-\d{2}$")
                self.assertNotEqual(profile.id, profiles.EXISTING)

    def test_front_matter_errors(self) -> None:
        with self.assertRaises(ValueError):
            profiles.parse("no front matter")
        with self.assertRaises(ValueError):
            profiles.parse("+++\nid = 'x'\n")
        meta, body = profiles.parse("+++\r\nid = 'x'\r\n+++\r\n\r\n## Rules\r\n")
        self.assertEqual(meta["id"], "x")
        self.assertEqual(body, "## Rules\n")
        with self.assertRaises(ValueError):
            profiles._profile({"id": "x"}, "")

    def test_rules_text_names_and_problems(self) -> None:
        cfg = {"architecture": {"android": "mvi", "ios": "existing", "web": "x"}}
        text = profiles.rules_text(cfg, ["android", "ios"])
        self.assertIn("### Android: MVI-flavored MVVM", text)
        self.assertIn("onIntent", text)
        self.assertIn("### iOS: the project's own pattern", text)
        self.assertIn("Existing code keeps its own style", text)
        self.assertEqual(profiles.rules_text({}), "")
        self.assertEqual(
            profiles.names(cfg), "Android: MVI-flavored MVVM; iOS: the project's own pattern"
        )
        problems = profiles.problems({"architecture": {"android": "mvx", "web": "x"}})
        self.assertEqual(len(problems), 2)
        self.assertEqual(profiles.problems({"architecture": {"android": "existing"}}), [])


class AndroidAnalyzerTests(TempHomeTestCase):
    def test_clean_mvi_project(self) -> None:
        root = android_project(self.tmp / "app", mvi=9, udf=1)
        report = detect.android(root)
        self.assertEqual(report.status, detect.CLEAN)
        self.assertEqual(report.dominant, "mvi")
        self.assertEqual(report.consistency, 90)
        self.assertIn("MVI-flavored MVVM in 9 of 10 ViewModels (90%)", report.found())

    def test_mixed_project_and_notes(self) -> None:
        extra = {
            "app/src/main/java/com/x/OldViewModel.kt": (
                "import retrofit2.Retrofit\nclass OldViewModel : ViewModel() {\n"
                "  val items = MutableLiveData<List<String>>()\n}\n"
            ),
            "app/src/main/java/com/x/SettingsScreen.kt": (
                "import okhttp3.OkHttpClient\n@Composable fun SettingsScreen() {}\n"
            ),
            "app/src/main/java/com/x/Huge.kt": "val x = 1\n" * 1200,
            "app/src/test/java/com/x/M0ViewModelTest.kt": "class M0ViewModelTest\n",
            "app/src/main/java/com/x/BaseViewModel.kt": "abstract class BaseViewModel\n",
        }
        root = android_project(self.tmp / "app", mvi=3, udf=2, extra=extra)
        report = detect.android(root)
        self.assertEqual(report.counts, {"mvi": 3, "mvvm-udf": 3})
        self.assertEqual(report.status, detect.MIXED)
        notes = "\n".join(report.notes)
        self.assertIn("LiveData", notes)
        self.assertIn("OldViewModel.kt", notes)
        self.assertIn("SettingsScreen.kt", notes)
        self.assertIn("Huge.kt (1,201 lines)", notes)
        self.assertIn("1 ViewModel test file for 6 ViewModels", notes)

    def test_new_and_unclear(self) -> None:
        small = android_project(self.tmp / "small", mvi=0, udf=0)
        self.assertEqual(detect.android(small).status, detect.NEW)
        big = android_project(
            self.tmp / "big",
            mvi=0,
            udf=0,
            extra={f"app/src/main/java/com/x/F{i}.kt": "fun f() {}\n" for i in range(35)},
        )
        report = detect.android(big)
        self.assertEqual(report.status, detect.UNCLEAR)
        self.assertIn("no ViewModels found in 35 source files", report.found())

    def test_collection_reduce_is_not_mvi(self) -> None:
        root = write(
            self.tmp / "app",
            {
                "a/ListViewModel.kt": (
                    "class ListViewModel : ViewModel() {\n"
                    "  val total = listOf(1, 2).reduce { acc, i -> acc + i }\n}\n"
                ),
                "a/OrbitViewModel.kt": (
                    "class OrbitViewModel : ContainerHost<State, Effect>, ViewModel() {\n"
                    "  fun add() = intent { reduce { state.copy(n = 1) } }\n}\n"
                ),
            },
        )
        self.assertEqual(detect.android(root).counts, {"mvvm-udf": 1, "mvi": 1})


class OtherPlatformTests(TempHomeTestCase):
    def test_kmp_share_levels_and_swift_bridge(self) -> None:
        common = "shared/src/commonMain/kotlin/com/x"
        ui = write(
            self.tmp / "ui",
            {
                f"{common}/HomeScreen.kt": "@Composable fun HomeScreen() {}\n",
                "shared/build.gradle.kts": 'plugins { id("co.touchlab.skie") }\n',
            },
        )
        report = detect.kmp(ui)
        self.assertEqual((report.dominant, report.status), ("shared-ui", detect.CLEAN))
        self.assertIn("@Composable code in 1 commonMain files", report.found())
        self.assertIn("SKIE", report.notes[0])
        logic = write(self.tmp / "logic", {f"{common}/HomeViewModel.kt": UDF_VM.format(name="H")})
        self.assertEqual(detect.kmp(logic).dominant, "shared-logic")
        data = write(self.tmp / "data", {f"{common}/Repo.kt": "class Repo\n"})
        self.assertEqual(detect.kmp(data).dominant, "shared-data")
        self.assertEqual(detect.kmp(self.tmp / "data" / "missing").status, detect.NEW)

    def test_ios_patterns_and_deployment_target(self) -> None:
        root = write(
            self.tmp / "ios",
            {
                "App/Home/HomeViewModel.swift": (
                    "@Observable final class HomeViewModel { var items: [Item] = [] }\n"
                ),
                "App/Old/OldViewModel.swift": "final class OldViewModel: ObservableObject {}\n",
                "App/Settings/SettingsViewController.swift": (
                    "final class SettingsViewController: UIViewController {}\n"
                ),
                "App.xcodeproj/project.pbxproj": "IPHONEOS_DEPLOYMENT_TARGET = 16.0;\n",
                "AppTests/HomeTests.swift": "import XCTest\nfinal class T: XCTestCase {}\n",
            },
        )
        report = detect.ios(root)
        self.assertEqual(report.counts, {"mvvm-observable": 2, "uikit-existing": 1})
        notes = "\n".join(report.notes)
        self.assertIn("Deployment target: iOS 16.", notes)
        self.assertIn("new view models use ObservableObject", notes)
        self.assertIn("ObservableObject, the form from before iOS 17, in 1 view model", notes)
        self.assertIn("Tests: 1 test file.", notes)
        tca = write(
            self.tmp / "tca",
            {"App/Feature.swift": "import ComposableArchitecture\n@Reducer struct Feature {}\n"},
        )
        self.assertEqual(detect.ios(tca).dominant, "tca")
        mv = write(
            self.tmp / "mv",
            {
                "App/HomeView.swift": (
                    "struct HomeView: View {\n  @Environment(Library.self) private var library\n}\n"
                ),
                "Package.swift": "platforms: [.iOS(.v17)]\n",
            },
        )
        report = detect.ios(mv)
        self.assertEqual(report.dominant, "mv")
        self.assertIn("Deployment target: iOS 17.", report.notes)

    def test_flutter_patterns(self) -> None:
        root = write(
            self.tmp / "flutter",
            {
                "lib/login/bloc/login_bloc.dart": (
                    "class LoginBloc extends Bloc<LoginEvent, LoginState> {}\n"
                ),
                "lib/home/home_cubit.dart": "class HomeCubit extends Cubit<HomeState> {}\n",
                "lib/home/home_cubit.g.dart": "class X extends Cubit<int> {}\n" * 5,
                "lib/cart/cart_controller.dart": (
                    "@riverpod\nclass CartController extends _$CartController {}\n"
                ),
                "test/login_test.dart": "void main() {}\n",
            },
        )
        report = detect.flutter(root)
        self.assertEqual(report.counts, {"bloc": 2, "riverpod": 1})
        self.assertEqual(report.status, detect.MIXED)
        self.assertIn("Tests: 1 test file.", report.notes)
        getx = write(
            self.tmp / "getx",
            {f"lib/c{i}.dart": f"class C{i} extends GetxController {{}}\n" for i in range(5)},
        )
        report = detect.flutter(getx)
        self.assertEqual((report.dominant, report.status), ("GetX", detect.OTHER))
        notifier = write(
            self.tmp / "mvvm",
            {"lib/ui/home/home_viewmodel.dart": "class HomeViewModel extends ChangeNotifier {}\n"},
        )
        self.assertEqual(detect.flutter(notifier).dominant, "mvvm")

    def test_react_native_patterns(self) -> None:
        redux = write(
            self.tmp / "redux",
            {
                "src/features/cart/cartSlice.ts": "export const s = createSlice({ name: 'c' })\n",
                "src/services/api.ts": "export const api = createApi({})\n",
                "node_modules/x/index.js": "createSlice(createSlice())\n",
            },
        )
        report = detect.react_native(redux)
        self.assertEqual(report.counts, {"redux-toolkit": 2})
        self.assertIn("Code is grouped in feature folders.", report.notes)
        expo = write(
            self.tmp / "expo",
            {
                "src/features/feed/api.ts": (
                    "import { useQuery } from '@tanstack/react-query'\n"
                    "export const usePosts = () => useQuery({})\n"
                ),
                "src/features/auth/use-auth-store.ts": (
                    "import { create } from 'zustand'\nexport const useAuth = create(() => ({}))\n"
                ),
            },
        )
        self.assertEqual(detect.react_native(expo).counts, {"feature-expo": 2})
        ignite = write(
            self.tmp / "ignite",
            {
                "ignite/templates/screen/NAMEScreen.tsx.ejs": "x\n",
                "app/models/RootStore.ts": "export const RootStore = types.model({})\n",
            },
        )
        report = detect.react_native(ignite)
        self.assertEqual(report.dominant, "ignite")
        self.assertNotIn("MobX-State-Tree", report.others)
        self.assertIn("Ignite's generators", report.found())

    def test_sources_skip_build_output_and_share_files(self) -> None:
        root = write(
            self.tmp / "app",
            {
                "app/build/generated/X.kt": "class XViewModel : ViewModel()\n",
                ".hidden/Y.kt": "class YViewModel : ViewModel()\n",
                "app/src/main/A.kt": "a\n",
                "app/build.gradle.kts": "plugins {}\n",
            },
        )
        sources = Sources(root)
        self.assertEqual([f.rel for f in sources.files(".kt")], ["app/src/main/A.kt"])
        both = sources.files(".kts", "build.gradle.kts")
        self.assertEqual([f.rel for f in both], ["app/build.gradle.kts"])
        self.assertEqual([f.rel for f in sources.files(".kts")], ["app/build.gradle.kts"])


class QuestionTests(TempHomeTestCase):
    def report(self, counts: dict[str, int], others: dict[str, int] | None = None, files: int = 50):
        return detect.Report("android", "ViewModels", counts, others or {}, files=files)

    def test_clean_is_confirmed_in_one_answer(self) -> None:
        prompter, _ = scripted([""])
        self.assertEqual(ask_architecture(prompter, self.report({"mvi": 9, "mvvm-udf": 1})), "mvi")
        prompter, _ = scripted(["n", "1"])
        choice = ask_architecture(prompter, self.report({"mvi": 9, "mvvm-udf": 1}))
        self.assertEqual(choice, "mvvm-udf")

    def test_new_project_defaults_to_the_recommended_profile(self) -> None:
        prompter, said = scripted([""])
        self.assertEqual(ask_architecture(prompter, self.report({}, files=3)), "mvvm-udf")
        self.assertTrue(any("recommended for new projects" in line for line in said))

    def test_mixed_defaults_to_the_most_used_and_offers_the_own_pattern(self) -> None:
        prompter, said = scripted([""])
        choice = ask_architecture(prompter, self.report({"mvi": 3, "mvvm-udf": 4}))
        self.assertEqual(choice, "mvvm-udf")
        self.assertTrue(any(OWN_PATTERN in line for line in said))
        self.assertTrue(any("new code only" in line for line in said))

    def test_other_and_unclear_default_to_the_own_pattern(self) -> None:
        prompter, said = scripted([""])
        report = detect.Report("flutter", "state classes", {}, {"GetX": 5}, files=40)
        self.assertEqual(ask_architecture(prompter, report), architecture.EXISTING)
        self.assertTrue(any("GetX" in line for line in said))
        prompter, said = scripted(["2"])
        self.assertEqual(ask_architecture(prompter, self.report({})), "mvvm-udf")
        self.assertTrue(any("No known pattern" in line for line in said))

    def test_a_previous_choice_is_the_default(self) -> None:
        prompter, _ = scripted([""])
        report = self.report({"mvi": 9, "mvvm-udf": 1})
        self.assertEqual(ask_architecture(prompter, report, current="mvvm-udf"), "mvvm-udf")


class SetupAndScanTests(TempHomeTestCase):
    def setUp(self) -> None:
        super().setUp()
        home = str(self.tmp / "user")
        self._env = mock.patch.dict(os.environ, {"HOME": home, "USERPROFILE": home})
        self._env.start()

    def tearDown(self) -> None:
        self._env.stop()
        super().tearDown()

    def test_setup_saves_the_choice_and_the_scan_marks_it_confirmed(self) -> None:
        root = android_project(make_repo(self.tmp / "app"), mvi=5, udf=0)
        prompter, said = scripted([])
        cfg = setup_project(prompter, root)
        self.assertEqual(cfg["architecture"], {"android": "mvi"})
        saved = config.load_project(ProjectPaths(root))
        self.assertEqual(saved["architecture"], {"android": "mvi"})
        understanding = ProjectPaths(root).understanding.read_text(encoding="utf-8")
        self.assertIn("Android, new code: MVI-flavored MVVM [confirmed]", understanding)
        self.assertIn("MVI-flavored MVVM in 5 of 5 ViewModels (100%) [detected]", understanding)
        agents = (root / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("Architecture for new code: Android: MVI-flavored MVVM", agents)
        self.assertTrue(any("Android architecture:" in line for line in said))

    def test_kmp_with_shared_ui_does_not_ask_about_ios(self) -> None:
        root = make_repo(self.tmp / "kmp")
        write(
            root,
            {
                "settings.gradle.kts": 'include(":composeApp")\n',
                "composeApp/build.gradle.kts": (
                    'plugins { kotlin("multiplatform"); id("com.android.application") }\n'
                ),
                "composeApp/src/commonMain/kotlin/App.kt": "@Composable fun App() {}\n",
                "iosApp/iosApp.xcodeproj/project.pbxproj": "// ios\n",
                "iosApp/iosApp/ContentView.swift": "struct ContentView: View {}\n",
            },
        )
        prompter, said = scripted([])
        cfg = setup_project(prompter, root)
        self.assertEqual(cfg["architecture"].get("kmp"), "shared-ui")
        self.assertNotIn("ios", cfg["architecture"])
        self.assertTrue(any("shared Kotlin code decides" in line for line in said))
        text = ProjectPaths(root).understanding.read_text(encoding="utf-8")
        self.assertIn("iOS: follows the Kotlin Multiplatform choice above", text)

    def test_scan_without_a_choice_says_so(self) -> None:
        root = android_project(make_repo(self.tmp / "app"), mvi=2, udf=2)
        text = scan(root)
        self.assertIn("[unsure]", text)
        self.assertIn("New code: not chosen yet", text)

    def test_generator_leaves_the_lead_line_out_without_a_choice(self) -> None:
        root = make_repo(self.tmp / "app")
        generator.sync_project(root, {"lead": {"name": "Hamoda"}})
        self.assertNotIn("Architecture for new code", (root / "AGENTS.md").read_text())


class DoctorTests(TempHomeTestCase):
    def test_doctor_names_the_choice_or_asks_for_one(self) -> None:
        from mobile_harness.doctor import architecture_checks

        lines = architecture_checks(["android", "ios"], {"architecture": {"android": "mvi"}})
        self.assertEqual([line.ok for line in lines], [True, None])
        self.assertIn("MVI-flavored MVVM", lines[0].render())
        self.assertIn("setup project", lines[1].render())
        shared = architecture_checks(["kmp", "ios"], {"architecture": {"kmp": "shared-ui"}})
        self.assertEqual([line.name for line in shared], ["architecture (Kotlin Multiplatform)"])


class CliTests(TempHomeTestCase):
    def run_cli(self, *argv: str, root: Path | None = None) -> tuple[int, str]:
        out = io.StringIO()
        with (
            mock.patch("mobile_harness.cli.find_project_root", return_value=root),
            mock.patch("sys.stdout", out),
        ):
            code = main(list(argv))
        return code, out.getvalue()

    def test_list_profile_and_show(self) -> None:
        code, out = self.run_cli("architecture", "list")
        self.assertEqual(code, 0)
        self.assertIn("android/mvi", out)
        self.assertIn("react-native/ignite", out)
        code, out = self.run_cli("arch", "profile", "flutter/bloc")
        self.assertEqual(code, 0)
        self.assertIn("## Rules for agents", out)
        self.assertIn("https://", out)
        self.assertEqual(self.run_cli("arch", "profile", "flutter/nope")[0], 1)
        root = android_project(make_repo(self.tmp / "app"), mvi=3, udf=0)
        paths = ProjectPaths(root).ensure()
        config.save_project({"architecture": {"android": "mvi"}}, paths)
        code, out = self.run_cli("architecture", root=root)
        self.assertEqual(code, 0)
        self.assertIn("New code: MVI-flavored MVVM", out)
        self.assertIn("What the agents are told", out)

    def test_config_set_writes_architecture_to_the_project(self) -> None:
        root = android_project(make_repo(self.tmp / "app"), mvi=1, udf=0)
        ProjectPaths(root).ensure()
        code, out = self.run_cli("config", "set", "architecture.android", '"mvx"', root=root)
        self.assertEqual(code, 1)
        self.assertIn("must be one of", out)
        code, _ = self.run_cli("config", "set", "architecture.android", '"mvi"', root=root)
        self.assertEqual(code, 0)
        self.assertEqual(
            config.load_project(ProjectPaths(root))["architecture"], {"android": "mvi"}
        )
        self.assertNotIn("architecture", config.load_global())


if __name__ == "__main__":
    import unittest

    unittest.main()
