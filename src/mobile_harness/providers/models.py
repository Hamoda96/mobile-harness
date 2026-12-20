"""The models each CLI offers, the models the user allows, and the model for each role.

- Claude Code has no command that lists models. Its aliases (`haiku`, `sonnet`, `opus`,
  `fable`) always point to the current version, so they are what we offer.
- Codex prints its model catalog as JSON with `codex debug models`.
- Antigravity lists models with `agy models`: one per line, the id first.

What the CLIs list is cached in ~/.mobile-harness/state/models.json for a week.
The user's allowed list lives in the config (`allowed_models.<provider>`): the Lead may
pick a model for a role only from it, with a reason. A model outside it needs the user.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from .. import proc
from ..config.schema import PROVIDERS, ROLES, SIZES
from ..paths import global_state_dir

CLAUDE_ALIASES = ["haiku", "sonnet", "opus", "fable"]
CACHE_FOR = timedelta(days=7)
LIST_TIMEOUT_S = 30

# "We pick": the defaults per role and task size. Empty means the CLI's own default,
# which Codex and Antigravity keep pointed at their recommended model. Claude's aliases
# are stable, so they are set: Opus for planning and review, Sonnet for small work.
RECOMMENDED: dict[str, dict[str, dict[str, str]]] = {
    "claude": {
        "planner": {"S": "sonnet", "M": "opus", "L": "opus"},
        "implementer": {"S": "sonnet", "M": "sonnet", "L": "opus"},
        "qa": {"S": "sonnet", "M": "opus", "L": "opus"},
    },
}
RECOMMENDED_ALLOWED = {"claude": ["haiku", "sonnet", "opus"]}

# The step-up ladder: weakest first. After a failed fix or a failed QA the Implementer
# moves to the next model on it that the user allows, or to more effort when there is
# none. Codex and Antigravity rename their models often, so their ladders are the user's
# (`router.ladder.<provider>`); without one they only step up in effort.
LADDER: dict[str, list[str]] = {"claude": ["haiku", "sonnet", "opus", "fable"]}
EFFORTS = ("low", "medium", "high")

_MODEL_ID = re.compile(r"[a-z0-9][a-z0-9._:/\[\]-]*")
_HIDDEN = {"hide", "hidden", "none", "internal"}


# ---- what the CLIs offer ----------------------------------------------------------------


def parse_codex(text: str) -> list[str]:
    """`codex debug models`: {"models": [{"slug": ..., "visibility": ...}]} or a list."""
    try:
        data: Any = json.loads(text)
    except ValueError:
        return []
    entries = data.get("models", []) if isinstance(data, dict) else data
    if not isinstance(entries, list):
        return []
    ranked: list[tuple[float, int, str]] = []
    for index, entry in enumerate(entries):
        if isinstance(entry, str):
            ranked.append((1e9, index, entry))
            continue
        if not isinstance(entry, dict):
            continue
        if str(entry.get("visibility", "list")).lower() in _HIDDEN:
            continue
        slug = entry.get("slug") or entry.get("id") or entry.get("model")
        if isinstance(slug, str) and slug.strip():
            priority = entry.get("priority")
            rank = float(priority) if isinstance(priority, int | float) else 1e9
            ranked.append((rank, index, slug.strip()))
    return _unique([slug for _, _, slug in sorted(ranked)])


def parse_agy(text: str) -> list[str]:
    """`agy models`: lines like `gemini-4-neon-high    Gemini 4 Neon (High)`."""
    stripped = text.strip()
    if stripped.startswith(("{", "[")):
        try:
            data = json.loads(stripped)
        except ValueError:
            data = None
        if data is not None:
            return _unique(_ids_in(data))
    found = []
    for line in text.splitlines():
        token = line.strip().split(maxsplit=1)[0] if line.strip() else ""
        token = token.strip("*•-").strip() if token.startswith(("*", "•")) else token
        if _MODEL_ID.fullmatch(token) and ("-" in token or any(c.isdigit() for c in token)):
            found.append(token)
    return _unique(found)


def _ids_in(node: Any) -> list[str]:
    if isinstance(node, list):
        return [found for item in node for found in _ids_in(item)]
    if isinstance(node, dict):
        for key in ("id", "slug", "model", "name"):
            value = node.get(key)
            if isinstance(value, str) and _MODEL_ID.fullmatch(value.strip().lower()):
                return [value.strip()]
        return [found for value in node.values() for found in _ids_in(value)]
    return []


def _unique(items: list[str]) -> list[str]:
    seen: set[str] = set()
    return [x for x in items if not (x in seen or seen.add(x))]


def fetch(provider: str) -> list[str] | None:
    """Ask the CLI which models it offers. None when it cannot say."""
    if provider == "claude":
        return list(CLAUDE_ALIASES)
    from . import REGISTRY

    exe = REGISTRY[provider].executable() if provider in REGISTRY else None
    if exe is None:
        return None
    argv = {"codex": [exe, "debug", "models"], "agy": [exe, "models"]}.get(provider)
    if argv is None:
        return None
    result = proc.run(argv, timeout=LIST_TIMEOUT_S, env={"NO_COLOR": "1"})
    if not result.ok:
        return None
    models = parse_codex(result.stdout) if provider == "codex" else parse_agy(result.stdout)
    return models or None


def _cache_path() -> Path:
    return global_state_dir() / "models.json"


def _load_cache() -> dict[str, Any]:
    try:
        return json.loads(_cache_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_cache(data: dict[str, Any]) -> None:
    path = _cache_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(tmp, path)


@dataclass
class Listed:
    models: list[str]
    at: str | None  # when the CLI was asked (ISO time), None if never

    @property
    def known(self) -> bool:
        return self.at is not None


def listed(provider: str, *, refresh: bool = False) -> Listed:
    """The models a CLI offers: from the cache, or asked again when old or on refresh."""
    cache = _load_cache()
    entry = cache.get(provider) or {}
    fresh = False
    if entry.get("at"):
        try:
            fresh = datetime.now(UTC) - datetime.fromisoformat(entry["at"]) < CACHE_FOR
        except ValueError:
            fresh = False
    if refresh or not fresh:
        models = fetch(provider)
        if models is not None:
            entry = {"models": models, "at": datetime.now(UTC).isoformat(timespec="seconds")}
            cache[provider] = entry
            _save_cache(cache)
    return Listed(list(entry.get("models", [])), entry.get("at"))


# ---- the user's choices -----------------------------------------------------------------


def allowed(cfg: dict[str, Any], provider: str) -> list[str]:
    return [str(m) for m in cfg.get("allowed_models", {}).get(provider, []) if str(m).strip()]


def default_for(cfg: dict[str, Any], provider: str, role: str, size: str) -> str | None:
    value = cfg.get("models", {}).get(provider, {}).get(role, {}).get(size, "")
    return value or None


def apply_recommended(cfg: dict[str, Any], providers: list[str]) -> None:
    """ "We pick": fill the recommended defaults and allowed lists, keeping what is set."""
    for provider in providers:
        for role, sizes in RECOMMENDED.get(provider, {}).items():
            table = cfg.setdefault("models", {}).setdefault(provider, {}).setdefault(role, {})
            for size, model in sizes.items():
                if not table.get(size):
                    table[size] = model
        allow = cfg.setdefault("allowed_models", {})
        if not allow.get(provider):
            allow[provider] = list(
                RECOMMENDED_ALLOWED.get(provider) or listed(provider).models or []
            )


def ladder(cfg: dict[str, Any], provider: str) -> list[str]:
    """The provider's models from weakest to strongest: the user's, or ours."""
    value = (cfg.get("router") or {}).get("ladder", {}).get(provider)
    if isinstance(value, list) and value:
        return [str(m) for m in value if str(m).strip()]
    return list(LADDER.get(provider, []))


@dataclass(frozen=True)
class Step:
    model: str  # "" = the CLI's default
    effort: str | None  # None = the CLI's default
    what: str  # "model" or "effort"


def next_step(cfg: dict[str, Any], provider: str, model: str, effort: str | None) -> Step | None:
    """One step up from (model, effort): a stronger allowed model on the ladder, else more
    effort. None at the top. The CLI's default effort (None) counts as the top."""
    rungs = ladder(cfg, provider)
    allow = allowed(cfg, provider)
    if model in rungs:
        for candidate in rungs[rungs.index(model) + 1 :]:
            if candidate in allow:
                return Step(candidate, effort, "model")
    if effort in EFFORTS[:-1]:
        return Step(model, EFFORTS[EFFORTS.index(effort) + 1], "effort")
    return None


def problems(cfg: dict[str, Any]) -> list[str]:
    out = []
    router = cfg.get("router", {})
    if not isinstance(router.get("step_up", True), bool):
        out.append("router.step_up must be true or false")
    for provider, rungs in (router.get("ladder") or {}).items():
        if provider not in PROVIDERS:
            out.append(f"router.ladder.{provider}: unknown provider")
        elif not isinstance(rungs, list) or not all(isinstance(m, str) for m in rungs):
            out.append(f"router.ladder.{provider} must be a list of model names, weakest first")
    table = cfg.get("allowed_models", {})
    if not isinstance(table, dict):
        return ["allowed_models must be a table: allowed_models.<provider> = [models]"]
    for provider, models in table.items():
        if provider not in PROVIDERS:
            out.append(f"allowed_models.{provider}: unknown provider")
        elif not isinstance(models, list) or not all(isinstance(m, str) for m in models):
            out.append(f"allowed_models.{provider} must be a list of model names")
    return out


@dataclass(frozen=True)
class Choice:
    provider: str
    model: str
    in_allowed_list: bool


def resolve(cfg: dict[str, Any], spec: str) -> Choice | str:
    """'codex:gpt-6.2-sol', or a bare model name found in one provider's lists.

    Returns a Choice, or a plain-language reason it could not be resolved."""
    spec = spec.strip()
    providers = cfg.get("privacy", {}).get("allowed_providers", list(PROVIDERS))
    if ":" in spec and spec.split(":", 1)[0] in PROVIDERS:
        provider, model = spec.split(":", 1)
        model = model.strip()
        if provider not in providers:
            return f"{provider} is not allowed for this project."
        if not model:
            return "Name a model after the provider, for example codex:<model>."
        return Choice(provider, model, model in allowed(cfg, provider))
    owners = [p for p in providers if spec in allowed(cfg, p)]
    if not owners:
        owners = [p for p in providers if spec in listed(p).models]
    if len(owners) == 1:
        return Choice(owners[0], spec, spec in allowed(cfg, owners[0]))
    if len(owners) > 1:
        return f"{spec} is offered by {', '.join(owners)}. Write it as <provider>:{spec}."
    return (
        f"No allowed provider offers {spec}. Write it as <provider>:<model> "
        "(see: mobile-harness models)."
    )


def summary(cfg: dict[str, Any], provider: str) -> list[str]:
    """Lines for `mobile-harness models` and setup."""
    lines = []
    allow = allowed(cfg, provider)
    lines.append(
        "  Allowed for the Lead to pick: "
        + (", ".join(allow) if allow else "none (the Lead keeps the defaults)")
    )
    rungs = [m for m in ladder(cfg, provider) if m in allow]
    if (cfg.get("router") or {}).get("step_up", True):
        lines.append(
            "  After a failed fix or QA the Implementer steps up: "
            + (" → ".join(rungs) + ", then more effort" if len(rungs) > 1 else "more effort")
        )
    for role in ROLES:
        picks = [default_for(cfg, provider, role, size) or "CLI default" for size in SIZES]
        if len(set(picks)) == 1:
            lines.append(f"  {role}: {picks[0]}")
        else:
            lines.append(
                f"  {role}: " + ", ".join(f"{s} {m}" for s, m in zip(SIZES, picks, strict=True))
            )
    return lines
