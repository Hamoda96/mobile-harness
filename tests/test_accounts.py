from __future__ import annotations

import contextlib
import io
import json
import os
import stat
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from mobile_harness import accounts, cli, config
from mobile_harness.accounts import Account, parse_remote
from mobile_harness.config.schema import DEFAULT_PROJECT, deep_merge
from mobile_harness.guard.policy import Policy, Verdict
from mobile_harness.paths import ProjectPaths

from .helpers import TempHomeTestCase, git, make_repo

WORK = Account("work", "acme-dev", "Dev Acme", "dev@acme.example", ssh_key="")
PERSONAL = Account("personal", "me-dev", "Me Dev", "me@example.com")


class GitTestCase(TempHomeTestCase):
    """Git without this computer's config: no URL rewrites, helpers or identity."""

    def setUp(self) -> None:
        super().setUp()
        empty = self.tmp / "gitconfig"
        empty.write_text("", encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_CONFIG")}
        env.update({"GIT_CONFIG_GLOBAL": str(empty), "GIT_CONFIG_NOSYSTEM": "1"})
        self._git_env = mock.patch.dict(os.environ, env, clear=True)
        self._git_env.start()

    def tearDown(self) -> None:
        self._git_env.stop()
        super().tearDown()


def local(root: Path, key: str) -> list[str]:
    result = subprocess.run(
        ["git", "config", "--local", "--get-all", key], cwd=root, capture_output=True, text=True
    )
    return result.stdout.splitlines()


class ParseRemoteTests(unittest.TestCase):
    def test_ssh_and_https_forms(self) -> None:
        short = parse_remote("git@github.com:Hamoda96/app.git")
        assert short is not None
        self.assertEqual(
            (short.host, short.path, short.ssh, short.owner),
            ("github.com", "Hamoda96/app", True, "Hamoda96"),
        )
        full = parse_remote("ssh://git@github.com:22/acme/app")
        assert full is not None
        self.assertEqual((full.host, full.path, full.ssh), ("github.com", "acme/app", True))
        alias = parse_remote("git@github.com-work:acme/app.git")
        assert alias is not None
        self.assertEqual(alias.host, "github.com-work")
        https = parse_remote("https://someone@github.com/acme/app.git")
        assert https is not None
        self.assertEqual((https.host, https.path, https.ssh), ("github.com", "acme/app", False))

    def test_local_paths_are_not_remotes(self) -> None:
        for url in ("/srv/app.git", "../app", "C:/repos/app", "C:\\repos\\app", "file:///x"):
            self.assertIsNone(parse_remote(url), url)


class SettingsTests(unittest.TestCase):
    def test_ssh_remote_uses_the_account_key(self) -> None:
        account = Account("work", "acme-dev", "Dev", "dev@acme.example", ssh_key="/keys/id_work")
        wanted, notes = accounts.settings(account, parse_remote("git@github.com:acme/app.git"))
        self.assertEqual(wanted["user.email"], ["dev@acme.example"])
        self.assertEqual(
            wanted["core.sshCommand"], ['ssh -i "/keys/id_work" -o IdentitiesOnly=yes']
        )
        self.assertEqual(notes, [])

    def test_ssh_alias_and_no_key_leave_ssh_alone(self) -> None:
        account = Account("work", "acme-dev", "Dev", "dev@acme.example", ssh_key="/keys/id_work")
        wanted, notes = accounts.settings(account, parse_remote("git@github.com-work:acme/app.git"))
        self.assertNotIn("core.sshCommand", wanted)
        self.assertIn("github.com-work", notes[0])
        wanted, notes = accounts.settings(WORK, parse_remote("git@github.com:acme/app.git"))
        self.assertNotIn("core.sshCommand", wanted)
        self.assertIn("no SSH key", notes[0])

    def test_https_remote_asks_gh_through_a_helper(self) -> None:
        wanted, notes = accounts.settings(WORK, parse_remote("https://github.com/acme/app.git"))
        helpers = wanted["credential.https://github.com.helper"]
        self.assertEqual(helpers[0], "", "clears the global helpers for this repository")
        self.assertIn("git-credential --host github.com --login acme-dev", helpers[1])
        self.assertEqual(wanted["credential.https://github.com.username"], ["acme-dev"])
        self.assertEqual(notes, [])
        wanted, notes = accounts.settings(WORK, parse_remote("https://gitlab.com/acme/app.git"))
        self.assertEqual(set(wanted), {"user.name", "user.email"})
        self.assertIn("gitlab.com", notes[0])
        _, notes = accounts.settings(WORK, None)
        self.assertIn("No remote", notes[0])


class ConfigTests(unittest.TestCase):
    def test_problems(self) -> None:
        cfg = {
            "accounts": {
                "Work": {"login": "x", "name": "X", "email": "x@example.com"},
                "home": {"login": "", "name": "Y", "email": "nope"},
            },
            "git": {"account": "missing"},
        }
        found = accounts.problems(cfg)
        self.assertTrue(any(p.startswith("accounts.Work:") for p in found))
        self.assertIn("accounts.home needs login and name", found)
        self.assertIn("accounts.home.email is not an email address", found)
        self.assertIn("git.account is missing, which is not in [accounts]", found)
        self.assertEqual(accounts.problems({"accounts": {"work": WORK.to_cfg()}}), [])

    def test_saved_in_the_global_config(self) -> None:
        cfg = deep_merge(config.schema.DEFAULT_GLOBAL, {"accounts": {"work": WORK.to_cfg()}})
        self.assertEqual(config.validate(cfg), [])
        loaded = accounts.load(cfg)
        self.assertEqual(loaded["work"], WORK)


class PlanApplyTests(GitTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.root = make_repo(self.tmp / "app")
        git(self.root, "remote", "add", "origin", "https://github.com/acme/app.git")
        git(self.root, "config", "user.email", "old@example.com")
        (self.root / "README.md").write_text("app\n", encoding="utf-8")
        git(self.root, "add", ".")
        git(self.root, "commit", "-qm", "init")

    def use(self, account: Account | None) -> accounts.Plan:
        chosen = accounts.plan(self.root, account)
        accounts.apply(self.root, chosen)
        return chosen

    def test_use_switch_and_give_back(self) -> None:
        first = self.use(WORK)
        self.assertEqual(first.changes["user.email"], (["old@example.com"], ["dev@acme.example"]))
        self.assertEqual(local(self.root, "user.email"), ["dev@acme.example"])
        self.assertEqual(local(self.root, "user.name"), ["Dev Acme"])
        helpers = local(self.root, "credential.https://github.com.helper")
        self.assertEqual(helpers, ["", accounts.helper_command(WORK)])
        backups = list((ProjectPaths(self.root).dir / "backups").glob("git-config-*"))
        self.assertEqual(len(backups), 1)
        self.assertIn("old@example.com", backups[0].read_text(encoding="utf-8"))
        self.assertEqual(git(self.root, "status", "--porcelain"), "", "the state stays out of git")

        # Another account on an SSH remote: the HTTPS settings are given back.
        git(self.root, "remote", "set-url", "origin", "git@github.com:me-dev/app.git")
        key = self.tmp / "id_me"
        key.write_text("key\n", encoding="utf-8")
        personal = Account("personal", "me-dev", "Me Dev", "me@example.com", ssh_key=str(key))
        self.use(personal)
        self.assertEqual(local(self.root, "user.email"), ["me@example.com"])
        self.assertEqual(local(self.root, "credential.https://github.com.helper"), [])
        self.assertEqual(local(self.root, "core.sshCommand"), [accounts.ssh_command(personal)])
        self.assertEqual(accounts.state(self.root)["account"], "personal")

        # None: everything is as it was before the first account.
        self.use(None)
        self.assertEqual(local(self.root, "user.email"), ["old@example.com"])
        self.assertEqual(local(self.root, "user.name"), [])
        self.assertEqual(local(self.root, "core.sshCommand"), [])
        record = accounts.state(self.root)
        self.assertEqual((record["account"], record["set"], record["previous"]), ("", {}, {}))
        self.assertEqual(accounts.plan(self.root, None).changes, {}, "nothing left to give back")

    def test_a_value_you_changed_by_hand_is_yours(self) -> None:
        self.use(WORK)
        git(self.root, "config", "user.email", "mine@example.com")
        back = accounts.plan(self.root, None)
        self.assertIn("user.email", back.kept)
        self.assertNotIn("user.email", back.changes)
        accounts.apply(self.root, back)
        self.assertEqual(local(self.root, "user.email"), ["mine@example.com"])
        self.assertEqual(local(self.root, "user.name"), [])
        self.assertEqual(accounts.state(self.root)["set"], {})

    def test_each_backup_is_kept(self) -> None:
        self.use(WORK)
        self.use(None)
        self.use(WORK)
        backups = sorted((ProjectPaths(self.root).dir / "backups").glob("git-config-*"))
        self.assertEqual(len(backups), 3, "changes in the same second keep their own backup")
        self.assertIn("old@example.com", backups[0].read_text(encoding="utf-8"))

    def test_using_the_same_account_again_changes_nothing(self) -> None:
        self.use(WORK)
        again = accounts.plan(self.root, WORK)
        self.assertEqual(again.changes, {})
        self.assertIsNone(accounts.apply(self.root, again), "no backup without a change")


class CredentialHelperTests(GitTestCase):
    def run_helper(
        self, stdin: str, *args: str, token: str | None = "tok123"
    ) -> tuple[int, str, str, mock.MagicMock]:
        out, err = io.StringIO(), io.StringIO()
        with (
            mock.patch("sys.stdin", io.StringIO(stdin)),
            mock.patch.object(accounts, "gh_token", return_value=token) as gh_token,
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
        ):
            code = cli.main(
                ["git-credential", "--host", "github.com", "--login", "acme-dev", *args]
            )
        return code, out.getvalue(), err.getvalue(), gh_token

    def test_get_answers_for_its_host_and_login_only(self) -> None:
        code, out, _, gh_token = self.run_helper(
            "protocol=https\nhost=github.com\nusername=acme-dev\n\n", "get"
        )
        self.assertEqual((code, out), (0, "username=acme-dev\npassword=tok123\n"))
        self.assertEqual(gh_token.call_args.args[0].login, "acme-dev")
        _, out, _, _ = self.run_helper("protocol=https\nhost=gitlab.com\n\n", "get")
        self.assertEqual(out, "")
        _, out, _, _ = self.run_helper("protocol=https\nhost=github.com\nusername=other\n\n", "get")
        self.assertEqual(out, "")
        _, out, _, _ = self.run_helper("protocol=http\nhost=github.com\n\n", "get")
        self.assertEqual(out, "")

    def test_store_and_erase_do_nothing(self) -> None:
        for operation in ("store", "erase"):
            code, out, _, gh_token = self.run_helper(
                "protocol=https\nhost=github.com\npassword=x\n\n", operation
            )
            self.assertEqual((code, out), (0, ""))
            gh_token.assert_not_called()

    def test_no_token_says_how_to_sign_in(self) -> None:
        code, out, err, _ = self.run_helper(
            "protocol=https\nhost=github.com\n\n", "get", token=None
        )
        self.assertEqual((code, out), (0, ""))
        self.assertIn("gh auth login --hostname github.com", err)

    @unittest.skipUnless(os.name == "posix", "the fake gh is a shell script")
    def test_git_gets_the_token_from_gh_through_the_helper(self) -> None:
        bin_dir = self.tmp / "bin"
        bin_dir.mkdir()
        fake_gh = bin_dir / "gh"
        fake_gh.write_text(
            "#!/bin/sh\n"
            'if [ "$*" = "auth token --hostname github.com --user acme-dev" ]; then\n'
            "  echo tok-from-gh; exit 0\nfi\nexit 1\n",
            encoding="utf-8",
        )
        fake_gh.chmod(fake_gh.stat().st_mode | stat.S_IEXEC)
        root = make_repo(self.tmp / "app")
        git(root, "remote", "add", "origin", "https://github.com/acme/app.git")
        accounts.apply(root, accounts.plan(root, WORK))
        home = self.tmp / "user"
        home.mkdir()
        env = {
            **os.environ,
            "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
            "HOME": str(home),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_TERMINAL_PROMPT": "0",
            "PYTHONPATH": os.pathsep.join(p for p in sys.path if p),
        }
        result = subprocess.run(
            ["git", "credential", "fill"],
            cwd=root,
            env=env,
            input="protocol=https\nhost=github.com\npath=acme/app.git\n\n",
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("username=acme-dev", result.stdout)
        self.assertIn("password=tok-from-gh", result.stdout)


class GuardTests(GitTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.root = make_repo(self.tmp / "app")

    def verdict(self, command: str, role: str = "lead") -> Verdict:
        return Policy(self.root, role=role).check_command(command).verdict

    def test_agents_never_read_credentials(self) -> None:
        for command in (
            "git credential fill",
            "printf 'protocol=https\\nhost=github.com\\n' | git credential fill",
            "git credential-osxkeychain get",
            "git-credential-manager get",
            "mobile-harness git-credential --host github.com --login acme-dev get",
            "python3 -m mobile_harness git-credential --host github.com --login x get",
            "secret-tool lookup service github",
            "gh auth token --user acme-dev",
        ):
            self.assertEqual(self.verdict(command), Verdict.DENY, command)

    def test_changing_the_account_asks_and_reading_is_free(self) -> None:
        self.assertEqual(self.verdict("mobile-harness account use work"), Verdict.ASK)
        self.assertEqual(self.verdict("mh account add work --login x"), Verdict.ASK)
        self.assertEqual(self.verdict("mobile-harness account list"), Verdict.ALLOW)
        self.assertEqual(self.verdict("mobile-harness account check"), Verdict.ALLOW)
        self.assertEqual(self.verdict("mh account list", role="implementer"), Verdict.DENY)


class CliTests(GitTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.root = make_repo(self.tmp / "app")
        git(self.root, "remote", "add", "origin", "https://github.com/acme/app.git")
        self.cwd = os.getcwd()
        os.chdir(self.root)
        gh = mock.patch.multiple(
            accounts,
            gh_logins=mock.MagicMock(return_value=["acme-dev"]),
            gh_active_login=mock.MagicMock(return_value="acme-dev"),
            gh_available=mock.MagicMock(return_value=True),
            gh_token=mock.MagicMock(return_value="tok"),
        )
        gh.start()
        self.addCleanup(gh.stop)

    def tearDown(self) -> None:
        # Leave the folder before it is deleted: Windows cannot delete the current folder.
        os.chdir(self.cwd)
        super().tearDown()

    def run_cli(self, *args: str) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), mock.patch("sys.stdin", io.StringIO("")):
            code = cli.main(list(args))
        return code, out.getvalue()

    def add_work(self) -> None:
        code, out = self.run_cli(
            "account", "add", "work", "--login", "acme-dev", "--name", "Dev Acme",
            "--email", "dev@acme.example",
        )  # fmt: skip
        self.assertEqual(code, 0, out)

    def test_add_list_and_remove(self) -> None:
        self.add_work()
        self.assertEqual(config.load_global()["accounts"]["work"]["login"], "acme-dev")
        code, out = self.run_cli("account", "list")
        self.assertEqual(code, 0)
        self.assertIn("work: acme-dev on github.com, dev@acme.example", out)
        self.assertIn("gh is signed in on github.com as: acme-dev (active)", out)
        code, out = self.run_cli(
            "account", "add", "Bad Id", "--login", "x", "--name", "X", "--email", "x@y.z"
        )
        self.assertEqual(code, 1)
        self.assertIn("Not saved", out)
        code, out = self.run_cli(
            "account", "add", "home", "--login", "x", "--name", "X", "--email", "x@y.z",
            "--ssh-key", str(self.tmp / "no-such-key"),
        )  # fmt: skip
        self.assertEqual(code, 1)
        self.assertIn("is not a file", out)
        code, _ = self.run_cli("account", "remove", "work")
        self.assertEqual(code, 0)
        self.assertNotIn("work", config.load_global()["accounts"])

    def test_use_asks_first_then_applies_and_saves(self) -> None:
        self.add_work()
        paths = ProjectPaths(self.root)
        paths.ensure()
        config.save_project(deep_merge(DEFAULT_PROJECT, {}), paths)
        code, out = self.run_cli("account", "use", "work")
        self.assertEqual(code, 1, "no terminal and no --yes: nothing changes")
        self.assertIn("Add --yes", out)
        self.assertEqual(local(self.root, "user.email"), [])
        code, out = self.run_cli("account", "use", "work", "--yes")
        self.assertEqual(code, 0, out)
        self.assertIn("commits as Dev Acme <dev@acme.example>", out)
        self.assertIn("Backup of the old git config", out)
        self.assertEqual(local(self.root, "user.email"), ["dev@acme.example"])
        self.assertEqual(config.load_project(paths)["git"]["account"], "work")
        code, out = self.run_cli("account", "check")
        self.assertEqual(code, 0, out)
        self.assertIn("✓ pushes as acme-dev (the token stays in gh)", out)
        code, out = self.run_cli("account", "remove", "work")
        self.assertEqual(code, 1)
        self.assertIn("This project uses it", out)
        code, out = self.run_cli("account", "use", "none", "--yes")
        self.assertEqual(code, 0, out)
        self.assertEqual(local(self.root, "user.email"), [])
        self.assertEqual(config.load_project(paths)["git"]["account"], "")

    def test_use_works_before_project_setup_and_uninstall_gives_back(self) -> None:
        self.add_work()
        code, out = self.run_cli("account", "use", "work", "--yes")
        self.assertEqual(code, 0, out)
        self.assertFalse(ProjectPaths(self.root).config.exists(), "setup is not faked")
        self.assertEqual(accounts.chosen_id(self.root, {}), "work")
        code, out = self.run_cli("uninstall")
        self.assertEqual(code, 0, out)
        self.assertIn("gave back this repository's own git name", out)
        self.assertEqual(local(self.root, "user.email"), [])
        self.assertEqual(local(self.root, "credential.https://github.com.helper"), [])

    def test_unknown_account(self) -> None:
        code, out = self.run_cli("account", "use", "nobody", "--yes")
        self.assertEqual(code, 1)
        self.assertIn("No account nobody", out)


class DoctorTests(GitTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.root = make_repo(self.tmp / "app")
        git(self.root, "remote", "add", "origin", "https://github.com/acme/app.git")
        self.cfg = {"accounts": {"work": WORK.to_cfg()}, "git": {"account": "work"}}

    def lines(self, **gh: object) -> list[tuple[bool | None, str, str]]:
        values = {
            "gh_available": True,
            "gh_token": "tok",
            "gh_active_login": "acme-dev",
            "gh_logins": ["acme-dev"],
            **gh,
        }
        patches = {name: mock.MagicMock(return_value=value) for name, value in values.items()}
        with mock.patch.multiple(accounts, **patches):
            return accounts.doctor_lines(self.root, self.cfg)

    def test_wired_and_signed_in(self) -> None:
        accounts.apply(self.root, accounts.plan(self.root, WORK))
        found = self.lines(gh_active_login="someone-else")
        self.assertEqual([ok for ok, _, _ in found], [True, True, None])
        self.assertIn("gh in your terminal acts as someone-else", found[2][1])
        self.assertEqual(found[2][2], "gh auth switch --hostname github.com --user acme-dev")

    def test_problems_have_fixes(self) -> None:
        found = self.lines()
        self.assertFalse(found[0][0], "the commit email is not the account's")
        self.assertEqual(found[0][2], "mobile-harness account use work")
        self.assertFalse(found[1][0], "git does not ask gh")
        accounts.apply(self.root, accounts.plan(self.root, WORK))
        found = self.lines(gh_token=None)
        self.assertIn("gh is not signed in as acme-dev", found[1][1])
        self.cfg["git"]["account"] = "gone"
        found = self.lines()
        self.assertEqual(found[0][2], "mobile-harness account list")

    def test_missing_ssh_key(self) -> None:
        git(self.root, "remote", "set-url", "origin", "git@github.com:acme/app.git")
        self.cfg["accounts"]["work"]["ssh_key"] = str(self.tmp / "gone")
        found = self.lines()
        self.assertIn("the SSH key", found[1][1])
        self.assertFalse(found[1][0])

    def test_global_lines(self) -> None:
        key = self.tmp / "id_home"
        key.write_text("k\n", encoding="utf-8")
        cfg = {
            "accounts": {
                "work": WORK.to_cfg(),
                "home": {**PERSONAL.to_cfg(), "ssh_key": str(key)},
                "old": {**PERSONAL.to_cfg(), "ssh_key": str(self.tmp / "gone")},
                "side": {"login": "side", "name": "S", "email": "s@example.com"},
            }
        }
        with mock.patch.object(accounts, "gh_logins", return_value=["acme-dev"]) as logins:
            found = {detail.split(":")[0]: ok for ok, detail, _ in accounts.global_lines(cfg)}
        self.assertEqual(found, {"work": True, "home": True, "old": False, "side": None})
        self.assertEqual(logins.call_count, 1, "gh is asked once per host")

    def test_gh_env_only_when_gh_acts_as_someone_else(self) -> None:
        with mock.patch.multiple(
            accounts,
            gh_active_login=mock.MagicMock(return_value="me-dev"),
            gh_token=mock.MagicMock(return_value="tok"),
        ):
            self.assertEqual(accounts.gh_env(self.root, self.cfg), {"GH_TOKEN": "tok"})
        with mock.patch.object(accounts, "gh_active_login", return_value="acme-dev"):
            self.assertEqual(accounts.gh_env(self.root, self.cfg), {})
        self.assertEqual(accounts.gh_env(self.root, {}), {})

    def test_doctor_shows_the_account(self) -> None:
        from mobile_harness import doctor

        accounts.apply(self.root, accounts.plan(self.root, WORK))
        config.save_global(
            deep_merge(config.schema.DEFAULT_GLOBAL, {"accounts": self.cfg["accounts"]})
        )
        with mock.patch.multiple(
            accounts,
            gh_available=mock.MagicMock(return_value=True),
            gh_token=mock.MagicMock(return_value="tok"),
            gh_active_login=mock.MagicMock(return_value="acme-dev"),
            gh_logins=mock.MagicMock(return_value=["acme-dev"]),
        ):
            lines = doctor.project_checks(self.root)
        shown = [line.render() for line in lines if line.name == "account"]
        self.assertTrue(any("commits as Dev Acme" in line for line in shown), shown)
        record = json.loads((ProjectPaths(self.root).dir / "account.json").read_text("utf-8"))
        self.assertEqual(record["account"], "work")


if __name__ == "__main__":
    unittest.main()
