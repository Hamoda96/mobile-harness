"""Run a role on the best available provider, with fallback and a usage record."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from ..config.schema import VENDOR
from ..core.ledger import Ledger, Run
from ..debuglog import DebugLog
from .base import AgentCall, AgentResult, Provider
from .errors import SWITCH_PROVIDER, ErrorKind
from .fallback import Health, candidates, settings_role

RETRY_FORMAT = (
    "Your previous answer did not match the required JSON format ({problems}). "
    "Answer again with only the JSON object, and nothing else."
)


@dataclass
class RoleOutcome:
    result: AgentResult | None
    attempts: list[dict[str, Any]] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    same_vendor_review: bool = False

    @property
    def ok(self) -> bool:
        return self.result is not None and self.result.ok

    @property
    def provider(self) -> str | None:
        return self.result.provider if self.result else None

    def explain(self) -> str:
        """One plain line for the Lead to tell the user."""
        if self.ok:
            moved = [a for a in self.attempts if not a["ok"]]
            if moved:
                first = moved[0]
                return f"{first['provider']} {first['error']}; continued on {self.provider}."
            return f"Done on {self.provider}."
        parts = [f"{a['provider']}: {a['error']}" for a in self.attempts]
        parts += self.skipped
        return "No provider could run this step. " + "; ".join(parts)


def model_for(cfg: dict[str, Any], provider: str, role: str, size: str) -> str | None:
    value = cfg.get("models", {}).get(provider, {}).get(settings_role(role), {}).get(size, "")
    return value or None


def run_role(
    role: str,
    make_call: Callable[[str], AgentCall],
    cfg: dict[str, Any],
    *,
    registry: dict[str, Provider],
    health: Health,
    ledger: Ledger,
    log: DebugLog,
    task_id: str | None,
    author_vendor: str | None = None,
    prefer: str | None = None,
    only: frozenset[str] | None = None,
    only_why: str = "cannot do this step",
) -> RoleOutcome:
    """Try the role's providers in order. Limits and outages move to the next provider;
    other failures stop, so they are reported instead of hidden.

    `prefer` puts one provider first (a model chosen for this task), within the rule that
    a reviewer comes from another vendor than the author when one is available. `only`
    limits the providers (see fallback.candidates)."""
    order, skipped = candidates(
        role,
        cfg,
        registry,
        health,
        author_vendor=author_vendor,
        prefer=prefer,
        only=only,
        only_why=only_why,
    )
    outcome = RoleOutcome(result=None, skipped=skipped)
    for name in order:
        provider = registry[name]
        call = make_call(name)
        blocked = provider.precheck(call)
        if blocked is not None:
            until = health.mark_failure(
                name, blocked.error or ErrorKind.USAGE_LIMIT, blocked.retry_at
            )
            outcome.attempts.append(
                {
                    "provider": name,
                    "ok": False,
                    "error": str(blocked.error),
                    "message": blocked.error_message[:300],
                }
            )
            outcome.result = blocked
            log.event(
                "fallback",
                task=task_id,
                role=role,
                provider=name,
                error=str(blocked.error),
                before_run=True,
                resting_until=until.isoformat(),
            )
            continue
        result = provider.run(call)
        _record(ledger, log, task_id, role, call, result)
        if result.error == ErrorKind.BAD_OUTPUT and result.session_id:
            retry = AgentCall(
                **{
                    **call.__dict__,
                    "prompt": RETRY_FORMAT.format(problems=result.error_message[:300]),
                    "resume": result.session_id,
                }
            )
            result = provider.run(retry)
            _record(ledger, log, task_id, role, retry, result)
        outcome.attempts.append(
            {
                "provider": name,
                "ok": result.ok,
                "error": str(result.error) if result.error else None,
                "message": result.error_message[:300],
            }
        )
        outcome.result = result
        if result.ok:
            health.mark_success(name)
            outcome.same_vendor_review = bool(author_vendor and VENDOR.get(name) == author_vendor)
            return outcome
        if result.error in SWITCH_PROVIDER:
            until = health.mark_failure(name, result.error, result.retry_at)
            log.event(
                "fallback",
                task=task_id,
                role=role,
                provider=name,
                error=str(result.error),
                resting_until=until.isoformat(),
            )
            continue
        return outcome
    return outcome


def _record(
    ledger: Ledger,
    log: DebugLog,
    task_id: str | None,
    role: str,
    call: AgentCall,
    result: AgentResult,
) -> None:
    status = "ok" if result.ok else str(result.error or "failed")
    ledger.record(
        Run(
            task_id=task_id,
            role=role,
            provider=result.provider,
            model=call.model,
            status=status,
            duration_s=round(result.duration_s, 2),
            usage=result.usage,
            session_id=result.session_id,
        )
    )
    log.event(
        "agent_run",
        task=task_id,
        role=role,
        provider=result.provider,
        model=call.model,
        status=status,
        duration_s=round(result.duration_s, 2),
        tokens=result.usage.billable_tokens,
        session=result.session_id,
        error=result.error_message[:500] if not result.ok else None,
        denials=len(result.denials),
    )
