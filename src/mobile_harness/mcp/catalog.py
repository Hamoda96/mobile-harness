"""The MCP servers mobile-harness can add to a project: official sources, pinned versions,
telemetry off. Each one is added to every agent CLI the project allows, the same way.

The server names are the ones the publishers' own docs use, so a server you already
added by hand is found and left alone instead of being added twice.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Server:
    name: str  # its key in each CLI's config, as the publisher's docs name it
    title: str
    about: str
    publisher: str
    source: str  # where to read about it
    platforms: tuple[str, ...]
    tier: str  # core (offered by setup) or optional
    command: str = ""  # a local server...
    args: tuple[str, ...] = ()
    env: tuple[tuple[str, str], ...] = ()
    url: str = ""  # ...or a remote one
    headers: tuple[tuple[str, str], ...] = ()  # sent to a remote server
    needs: tuple[str, ...] = ()  # mac, node, xcode, dart, maestro
    notes: str = ""
    aliases: tuple[str, ...] = ()  # other names people give it
    codex: tuple[tuple[str, Any], ...] = ()  # extra Codex settings (timeouts)
    # The guard's knowledge of its tools. Tools in none of these sets follow the general
    # rules for MCP tools (see guard/mcp_rules.py).
    read_only: bool = False  # every tool only reads (documentation)
    read_tools: frozenset[str] = frozenset()  # safe for the read-only roles
    agent_tools: frozenset[str] = frozenset()  # team agents may use them without asking
    device_tools: frozenset[str] = frozenset()  # use a device, simulator or running app
    ask_tools: dict[str, str] = field(default_factory=dict)  # tool -> why it asks
    # A ticket tracker: every tool that does not only read changes your team's records
    # (a ticket, a comment, a status), so each one asks. Team agents never get it: the
    # Lead reads the ticket and puts its text in the task.
    tracker: bool = False

    def entry(self, cli: str) -> dict[str, Any]:
        """Its definition in one CLI's config (claude, codex or agy)."""
        if self.url:
            if cli == "claude":
                remote: dict[str, Any] = {"type": "http", "url": self.url}
                key = "headers"
            elif cli == "codex":
                remote, key = {"url": self.url}, "http_headers"
            else:
                remote, key = {"serverUrl": self.url}, "headers"
            if self.headers:
                remote[key] = dict(self.headers)
            return remote
        entry: dict[str, Any] = {"command": self.command, "args": list(self.args)}
        if self.env:
            entry["env"] = dict(self.env)
        if cli == "codex":
            entry.update(dict(self.codex))
        return entry

    @property
    def label(self) -> str:
        return f"{self.name} ({self.publisher})"

    def names(self) -> tuple[str, ...]:
        return (self.name, *self.aliases)


_MOBILEBUILD_READ = frozenset(
    {
        "discover_projs",
        "doctor",
        "get_app_bundle_id",
        "get_coverage_report",
        "get_device_app_path",
        "get_file_coverage",
        "get_mac_app_path",
        "get_mac_bundle_id",
        "get_sim_app_path",
        "list_devices",
        "list_schemes",
        "list_sims",
        "session_show_defaults",
        "show_build_settings",
        "swift_package_list",
        "xcode_ide_list_tools",
        "xcode_tools_bridge_status",
    }
)

SERVERS: tuple[Server, ...] = (
    Server(
        "MobileBuildMCP",
        "MobileBuildMCP",
        "builds and tests iOS apps with clear errors; with your OK it also runs them on a "
        "simulator, taps through the UI and takes screenshots",
        "Sentry, MIT",
        "https://github.com/getsentry/MobileBuildMCP",
        ("ios",),
        "core",
        command="npx",
        args=("-y", "mobilebuildmcp@2.7.1", "mcp"),
        env=(("MOBILEBUILDMCP_SENTRY_DISABLED", "true"),),
        needs=("mac", "node"),
        notes="Formerly XcodeBuildMCP. Its error reports to Sentry are off. Using a simulator "
        "or a device (install, launch, tap, screenshots) asks you first.",
        aliases=("XcodeBuildMCP", "mobile-build-mcp", "xcode-build-mcp"),
        codex=(("startup_timeout_sec", 60), ("tool_timeout_sec", 600)),
        read_tools=_MOBILEBUILD_READ,
        agent_tools=_MOBILEBUILD_READ
        | {
            "build_sim",
            "build_macos",
            "build_device",
            "clean",
            "test_sim",
            "test_macos",
            "swift_package_build",
            "swift_package_test",
            "session_clear_defaults",
            "session_set_defaults",
            "session_use_defaults_profile",
            "swift_package_clean",
            "swift_package_run",
            "swift_package_stop",
            "sync_xcode_defaults",
            "xcode_tools_bridge_disconnect",
            "xcode_tools_bridge_sync",
        },
        device_tools=frozenset(
            {
                "batch",
                "boot_sim",
                "build_run_device",
                "build_run_macos",
                "build_run_sim",
                "button",
                "debug_attach_sim",
                "debug_breakpoint_add",
                "debug_breakpoint_remove",
                "debug_continue",
                "debug_detach",
                "debug_lldb_command",
                "debug_stack",
                "debug_variables",
                "drag",
                "erase_sims",
                "gesture",
                "install_app_device",
                "install_app_sim",
                "key_press",
                "key_sequence",
                "launch_app_device",
                "launch_app_sim",
                "launch_mac_app",
                "long_press",
                "open_sim",
                "record_sim_video",
                "reset_sim_location",
                "screenshot",
                "set_sim_appearance",
                "set_sim_location",
                "sim_statusbar",
                "snapshot_ui",
                "stop_app_device",
                "stop_app_sim",
                "stop_mac_app",
                "swipe",
                "tap",
                "test_device",
                "toggle_connect_hardware_keyboard",
                "toggle_software_keyboard",
                "touch",
                "type_text",
                "wait_for_ui",
            }
        ),
        ask_tools={
            "scaffold_ios_project": "It creates a new Xcode project.",
            "scaffold_macos_project": "It creates a new Xcode project.",
            "manage_workflows": "It changes which tools the server offers.",
            "xcode_ide_call_tool": "It runs one of Xcode's own tools through the bridge.",
        },
    ),
    Server(
        "xcode",
        "Xcode MCP",
        "Xcode's own tools from the open Xcode: build, tests, issues, previews and documentation",
        "Apple",
        "https://developer.apple.com/documentation/xcode/giving-external-agents-access-to-xcode",
        ("ios",),
        "optional",
        command="xcrun",
        args=("mcpbridge",),
        needs=("mac", "xcode"),
        notes="Needs Xcode 26.3 or newer, open with this project, and Xcode > Settings > "
        "Intelligence > Allow External Agents to Use Xcode Tools. Xcode shows when an agent "
        "connects.",
        codex=(("tool_timeout_sec", 600),),
        device_tools=frozenset({"RunProject", "DeviceInteractionInstallAndRun"}),
        ask_tools={
            "XcodeNewProject": "It creates a new Xcode project.",
            "XcodeNewTarget": "It adds a target to the Xcode project.",
            "AddEntitlement": "It changes the app's entitlements (its capabilities).",
        },
    ),
    Server(
        "dart",
        "Dart and Flutter MCP",
        "the Dart analyzer, formatter, tests and pub.dev search for agents; with your OK it "
        "also runs the app, hot reloads it and reads its widget tree and errors",
        "the Dart team",
        "https://github.com/dart-lang/ai/tree/main/pkgs/dart_mcp_server",
        ("flutter",),
        "core",
        command="dart",
        args=("mcp-server",),
        env=(("DASH__SUPPRESS_ANALYTICS", "true"), ("FLUTTER_SUPPRESS_ANALYTICS", "true")),
        needs=("dart",),
        notes="Part of the Dart SDK (3.9 or newer), so its version is your SDK's. Analytics "
        "off. Adding packages with its pub tool asks you first; running the app asks too.",
        aliases=("dart-mcp", "dart_mcp", "dart-mcp-server"),
        read_tools=frozenset(
            {
                "analyze_files",
                "lsp",
                "pub_dev_search",
                "read_package_uris",
                "rip_grep_packages",
                "roots",
            }
        ),
        agent_tools=frozenset(
            {
                "analyze_files",
                "dart_fix",
                "dart_format",
                "lsp",
                "pub_dev_search",
                "read_package_uris",
                "rip_grep_packages",
                "roots",
                "run_tests",
            }
        ),
        device_tools=frozenset(
            {
                "dtd",
                "flutter_driver_command",
                "flutter_driver_user_journey_test",
                "get_active_location",
                "get_app_logs",
                "get_runtime_errors",
                "hot_reload",
                "hot_restart",
                "launch_app",
                "list_devices",
                "list_running_apps",
                "stop_app",
                "vm_service",
                "widget_inspector",
            }
        ),
        ask_tools={
            "pub": "It adds, removes or upgrades packages: a new package needs your OK.",
            "create_project": "It creates a new project.",
        },
    ),
    Server(
        "expo-mcp",
        "Expo MCP",
        "the Expo documentation, `npx expo install` with matching versions, and your EAS "
        "builds and workflows",
        "Expo",
        "https://docs.expo.dev/eas/ai/mcp/",
        ("react-native",),
        "optional",
        url="https://mcp.expo.dev/mcp",
        notes="A remote server that needs an Expo account (OAuth sign-in from the agent CLI). "
        "The agents' questions go to Expo. EAS builds and workflows may cost money on your "
        "plan, so the guard asks before tools that start or change them.",
        aliases=("expo",),
    ),
    Server(
        "kotlinlang",
        "Kotlin documentation",
        "searches and reads the official Kotlin documentation",
        "JetBrains",
        "https://github.com/Kotlin/kotlin-agent-skills#kotlin-documentation-mcp-server",
        ("android", "kmp"),
        "optional",
        url="https://mcp.kotlinlang.org/mcp",
        notes="A remote server: the agents' searches go to JetBrains.",
        aliases=("kotlin-docs",),
        read_only=True,
    ),
)

# agent-device: every tool that reaches a device or a simulator is a device tool, so it asks
# you, except in a device test you started or turned on (see core/device_session.py).
_AGENT_DEVICE_READ = frozenset({"capabilities", "devices", "doctor", "help"})
_AGENT_DEVICE_DEVICE = frozenset(
    {
        "action-button",
        "alert",
        "app-switcher",
        "apps",
        "appstate",
        "audio",
        "audit",
        "back",
        "batch",
        "boot",
        "click",
        "clipboard",
        "close",
        "debug",
        "diff",
        "events",
        "fill",
        "find",
        "focus",
        "fold",
        "gesture",
        "get",
        "hardware-button",
        "home",
        "hover",
        "is",
        "keyboard",
        "lock-screen",
        "logs",
        "longpress",
        "network",
        "open",
        "orientation",
        "perf",
        "press",
        "push",
        "react-native",
        "record",
        "screenshot",
        "scroll",
        "session",
        "settings",
        "shake",
        "shutdown",
        "snapshot",
        "swipe",
        "telephony",
        "trace",
        "trigger-app-event",
        "tv-remote",
        "type",
        "viewport",
        "wait",
    }
)

DEVICE_SERVERS: tuple[Server, ...] = (
    Server(
        "agent-device",
        "agent-device",
        "lets an agent open the app on an emulator, a simulator or a phone, tap through it, "
        "and save screenshots and video as evidence, in a device test you approved",
        "Callstack, MIT",
        "https://github.com/callstack/agent-device",
        ("android", "ios", "kmp", "flutter", "react-native"),
        "core",
        command="npx",
        args=("-y", "agent-device@0.22.4", "mcp"),
        env=(("AGENT_DEVICE_NO_UPDATE_NOTIFIER", "1"),),
        needs=("node",),
        notes="Needs Node.js 22.12 or newer; run `npx -y agent-device@0.22.4 doctor` once "
        "yourself. Agents use a device only in a device test: one you asked for, or the one "
        "setup turned on. Its update check is off, and it sends nothing else.",
        codex=(("startup_timeout_sec", 60), ("tool_timeout_sec", 600)),
        read_tools=_AGENT_DEVICE_READ,
        agent_tools=_AGENT_DEVICE_READ,
        device_tools=_AGENT_DEVICE_DEVICE,
        ask_tools={
            "uninstall": "It removes an app and its data from the device.",
            "install": "It installs an app file on the device (a device test installs the "
            "build itself).",
            "reinstall": "It removes the app and its data, then installs it again.",
            "install-from-source": "It downloads app builds from the internet.",
            "artifacts": "It can read a device cloud's session files.",
            "replay": "It runs a whole saved script on the device.",
            "test": "It runs whole saved test scripts on the device.",
        },
    ),
)

# The harness's own server: what only the harness may do for an agent (mcp/server.py).
HARNESS = Server(
    "mobile-harness",
    "mobile-harness",
    "types a test account's user name or password into the app for the device tester, so "
    "no agent ever sees the password",
    "mobile-harness",
    "https://github.com/Hamoda96/mobile-harness/blob/main/docs/device-testing.md",
    ("android", "ios", "kmp", "flutter", "react-native"),
    "optional",
    command="mobile-harness",
    args=("mcp", "serve"),
    notes="Part of mobile-harness: nothing is downloaded. `mobile-harness test-accounts add` "
    "adds it where agent-device is. Its one tool works only during a device test, for the "
    "tester agent.",
    # Codex hands a server only a few environment variables of its own.
    codex=(("env_vars", ["MOBILE_HARNESS_HOME", "DBUS_SESSION_BUS_ADDRESS"]),),
    device_tools=frozenset({"fill_test_account"}),
)

MAESTRO = Server(
    "maestro",
    "Maestro MCP",
    "Maestro's own tools: run a flow on a device, look at the screen, and the flow syntax",
    "mobile.dev, Apache-2.0",
    "https://docs.maestro.dev/getting-started/maestro-mcp",
    ("flutter", "react-native"),
    "optional",
    command="maestro",
    args=("mcp",),
    env=(("MAESTRO_CLI_NO_ANALYTICS", "1"), ("MAESTRO_DISABLE_UPDATE_CHECK", "true")),
    needs=("maestro",),
    notes="Uses your installed Maestro. The harness runs your .maestro/ flows itself; this "
    "server is for writing new flows with an agent. Analytics and the update check are off; "
    "Maestro Cloud tools ask first.",
    read_tools=frozenset({"cheat_sheet", "list_devices"}),
    agent_tools=frozenset({"cheat_sheet", "list_devices"}),
    device_tools=frozenset({"inspect_screen", "run", "take_screenshot"}),
    ask_tools={
        "run_on_cloud": "It uploads the app to Maestro Cloud, a paid service.",
        "list_cloud_devices": "It reads your Maestro Cloud account.",
        "get_cloud_run_status": "It reads your Maestro Cloud account.",
        "describe_cloud_run": "It reads your Maestro Cloud account.",
        "open_maestro_viewer": "It opens Maestro's viewer in your browser.",
    },
)

SERVERS += (*DEVICE_SERVERS, HARNESS, MAESTRO)

# Ticket trackers: offered by `mobile-harness tickets` and project setup, for any platform.
TRACKERS: tuple[Server, ...] = (
    Server(
        "linear",
        "Linear",
        "reads your Linear issues, projects and comments; with your OK it creates or updates them",
        "Linear",
        "https://linear.app/docs/mcp",
        (),
        "optional",
        url="https://mcp.linear.app/mcp",
        notes="A remote server run by Linear. Sign in once in each agent CLI (OAuth). Every "
        "change to an issue asks you first.",
        aliases=("linear-server",),
        tracker=True,
    ),
    Server(
        "atlassian",
        "Atlassian Rovo MCP (Jira, Confluence)",
        "reads your Jira issues and Confluence pages; with your OK it creates, edits or moves them",
        "Atlassian",
        "https://github.com/atlassian/atlassian-mcp-server",
        (),
        "optional",
        url="https://mcp.atlassian.com/v2/mcp",
        notes="A remote server run by Atlassian, for Jira Cloud and Confluence Cloud. Sign in "
        "once in each agent CLI (OAuth). Every change to an issue or a page asks you first.",
        aliases=("Atlassian-Rovo-MCP", "atlassian-rovo"),
        # Reads whose names do not say so: its home summary, and operations the server
        # itself runs at its read-only tier.
        read_tools=frozenset({"atlassianHome", "executeRead"}),
        tracker=True,
    ),
)

SERVERS += TRACKERS

BY_NAME = {server.name: server for server in SERVERS}


def find(name: str) -> Server | None:
    """The catalog server with this name or alias (any letter case)."""
    wanted = name.lower()
    for server in SERVERS:
        if wanted in (n.lower() for n in server.names()):
            return server
    return None


def for_platforms(platforms: list[str]) -> list[Server]:
    return [s for s in SERVERS if set(s.platforms) & set(platforms)]
