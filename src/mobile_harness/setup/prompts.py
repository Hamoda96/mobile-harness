"""Tiny terminal prompts that tests can drive."""

from __future__ import annotations

from collections.abc import Callable, Sequence


class Prompter:
    def __init__(
        self,
        ask: Callable[[str], str] = input,
        say: Callable[[str], None] = print,
    ) -> None:
        self._ask = ask
        self.say = say

    def text(self, question: str, default: str = "") -> str:
        hint = f" [{default}]" if default else ""
        answer = self._ask(f"{question}{hint}: ").strip()
        return answer or default

    def secret(self, question: str) -> str:
        """Hidden typing in a terminal; tests answer it like any other question."""
        if self._ask is input:
            import getpass

            return getpass.getpass(f"{question}: ").strip()
        return self._ask(f"{question}: ").strip()

    def confirm(self, question: str, default: bool = True) -> bool:
        hint = "Y/n" if default else "y/N"
        while True:
            answer = self._ask(f"{question} ({hint}): ").strip().lower()
            if not answer:
                return default
            if answer in ("y", "yes"):
                return True
            if answer in ("n", "no"):
                return False
            self.say("Please answer y or n.")

    def choose(self, question: str, options: Sequence[str], default: str | None = None) -> str:
        default = default or options[0]
        self.say(question)
        for index, option in enumerate(options, start=1):
            marker = " (default)" if option == default else ""
            self.say(f"  {index}. {option}{marker}")
        while True:
            answer = self._ask("Choose a number: ").strip()
            if not answer:
                return default
            if answer.isdigit() and 1 <= int(answer) <= len(options):
                return options[int(answer) - 1]
            if answer in options:
                return answer
            self.say("Please pick one of the numbers above.")

    def order(self, question: str, options: Sequence[str], default: Sequence[str]) -> list[str]:
        """An ordered subset, typed as names separated by commas."""
        current = ", ".join(default)
        while True:
            answer = self.text(f"{question} (comma-separated, first is tried first)", current)
            picked = [part.strip() for part in answer.split(",") if part.strip()]
            unknown = [p for p in picked if p not in options]
            if picked and not unknown:
                return picked
            self.say(f"Use only: {', '.join(options)}.")

    def pick_many(self, question: str, options: Sequence[str], default: Sequence[str]) -> list[str]:
        """Several of the options, by number or name, comma-separated."""
        self.say(question)
        for index, option in enumerate(options, start=1):
            marker = " (on)" if option in default else ""
            self.say(f"  {index}. {option}{marker}")
        while True:
            answer = self._ask(
                "Numbers or names, comma-separated, or 'all' (Enter keeps the ones marked on): "
            ).strip()
            if not answer:
                return [option for option in options if option in default]
            if answer.lower() == "all":
                return list(options)
            picked: list[str] = []
            unknown: list[str] = []
            for part in (part.strip() for part in answer.split(",")):
                if part.isdigit() and 1 <= int(part) <= len(options):
                    picked.append(options[int(part) - 1])
                elif part in options:
                    picked.append(part)
                elif part:
                    unknown.append(part)
            if picked and not unknown:
                return list(dict.fromkeys(picked))
            self.say("Please use the numbers or names above.")
