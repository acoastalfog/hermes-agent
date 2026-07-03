"""Validated per-model session controls.

The policy is UI metadata and an enforcement contract.  It never participates
in provider, endpoint, credential, transport, or request-body resolution.
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from hermes_constants import VALID_REASONING_EFFORTS, parse_reasoning_effort


class ModelControlPolicyError(ValueError):
    """An explicitly declared session-control policy is unsafe to use."""


def _provider_key(provider: str) -> str:
    value = str(provider or "").strip()
    return value.split(":", 1)[1] if value.lower().startswith("custom:") else value


def _same_provider(left: str, right: str) -> bool:
    return _provider_key(left).lower() == _provider_key(right).lower()


def _model_entry(config: dict, provider: str, model: str) -> dict | None:
    providers = config.get("providers")
    if not isinstance(providers, dict):
        return None
    key = _provider_key(provider)
    entry = providers.get(key)
    if not isinstance(entry, dict):
        for candidate_key, candidate in providers.items():
            if str(candidate_key).lower() == key.lower() and isinstance(candidate, dict):
                entry = candidate
                break
    if not isinstance(entry, dict):
        return None
    models = entry.get("models")
    if not isinstance(models, dict):
        return None
    model_entry = models.get(model)
    if not isinstance(model_entry, dict):
        for candidate_id, candidate in models.items():
            if str(candidate_id).lower() == str(model).lower() and isinstance(candidate, dict):
                model_entry = candidate
                break
    return model_entry if isinstance(model_entry, dict) else None


def _reasoning_policy(raw: Any) -> dict:
    if not isinstance(raw, dict):
        raise ModelControlPolicyError("session_controls.reasoning must be a mapping")
    mode = str(raw.get("mode") or "").strip().lower()
    if mode not in {"none", "selectable", "fixed"}:
        raise ModelControlPolicyError("invalid session_controls.reasoning mode")

    if mode == "none":
        if any(key in raw for key in ("allowed", "default", "value")):
            raise ModelControlPolicyError("reasoning mode none cannot declare values")
        return {"mode": "none"}

    if mode == "selectable":
        allowed = raw.get("allowed")
        if not isinstance(allowed, list) or not allowed:
            raise ModelControlPolicyError("selectable reasoning requires allowed values")
        normalized = [str(value or "").strip().lower() for value in allowed]
        if any(value not in VALID_REASONING_EFFORTS for value in normalized):
            raise ModelControlPolicyError("selectable reasoning has an unknown effort")
        if len(set(normalized)) != len(normalized):
            raise ModelControlPolicyError("selectable reasoning has duplicate efforts")
        default = str(raw.get("default") or "").strip().lower()
        if default not in normalized:
            raise ModelControlPolicyError("reasoning default must be in allowed values")
        if "value" in raw:
            raise ModelControlPolicyError("selectable reasoning cannot declare a fixed value")
        return {"mode": mode, "allowed": normalized, "default": default}

    if any(key in raw for key in ("allowed", "default")):
        raise ModelControlPolicyError("fixed reasoning cannot declare selectable values")
    value = str(raw.get("value") or "").strip().lower()
    if value not in (*VALID_REASONING_EFFORTS, "none"):
        raise ModelControlPolicyError("fixed reasoning requires a known value")
    label = str(raw.get("label") or "").strip()
    if not label:
        raise ModelControlPolicyError("fixed reasoning requires a label")
    return {"mode": mode, "value": value, "label": label}


def _fast_policy(raw: Any) -> dict:
    if not isinstance(raw, dict):
        raise ModelControlPolicyError("session_controls.fast must be a mapping")
    mode = str(raw.get("mode") or "").strip().lower()
    if mode not in {"none", "selectable", "fixed"}:
        raise ModelControlPolicyError("invalid session_controls.fast mode")
    if mode == "none":
        if "default" in raw or "value" in raw:
            raise ModelControlPolicyError("fast mode none cannot declare a value")
        return {"mode": "none"}
    key = "default" if mode == "selectable" else "value"
    value = raw.get(key)
    if not isinstance(value, bool):
        raise ModelControlPolicyError(f"fast mode {mode} requires boolean {key}")
    result = {"mode": mode, key: value}
    if mode == "fixed":
        label = str(raw.get("label") or "").strip()
        if not label:
            raise ModelControlPolicyError("fixed fast mode requires a label")
        result["label"] = label
    return result


def get_model_control_policy(
    config: dict, provider: str, model: str
) -> dict | None:
    """Return a normalized policy, ``None`` when absent, or fail closed."""
    entry = _model_entry(config, provider, model)
    if entry is None or "session_controls" not in entry:
        return None
    controls = entry.get("session_controls")
    if not isinstance(controls, dict):
        raise ModelControlPolicyError("session_controls must be a mapping")
    if set(controls) != {"reasoning", "fast"}:
        raise ModelControlPolicyError("session_controls must declare reasoning and fast")
    result = {
        "reasoning": _reasoning_policy(controls["reasoning"]),
        "fast": _fast_policy(controls["fast"]),
    }

    model_cfg = config.get("model") if isinstance(config.get("model"), dict) else {}
    if (
        _same_provider(provider, str(model_cfg.get("provider") or ""))
        and str(model).lower() == str(model_cfg.get("default") or "").lower()
    ):
        reasoning = result["reasoning"]
        expected = (
            reasoning.get("default")
            if reasoning["mode"] == "selectable"
            else reasoning.get("value")
        )
        if expected is not None:
            agent = config.get("agent") if isinstance(config.get("agent"), dict) else {}
            configured = agent.get("reasoning_effort")
            configured_value = "none" if configured is False else str(configured or "").strip().lower()
            if configured_value != expected:
                raise ModelControlPolicyError(
                    "session-control default does not match agent.reasoning_effort"
                )
        expected_fast = default_fast_enabled(result)
        agent = config.get("agent") if isinstance(config.get("agent"), dict) else {}
        configured_tier = str(agent.get("service_tier") or "").strip().lower()
        configured_fast = configured_tier in {"fast", "priority", "on"}
        if expected_fast is not None and configured_fast is not expected_fast:
            raise ModelControlPolicyError(
                "session-control default does not match agent.service_tier"
            )
    return deepcopy(result)


def validate_reasoning_choice(policy: dict | None, value: object) -> dict:
    """Validate one requested effort and return Hermes' runtime shape."""
    raw = "none" if value is False else str(value or "").strip().lower()
    if policy is None:
        parsed = parse_reasoning_effort(raw)
        if parsed is None:
            raise ModelControlPolicyError(f"unknown reasoning value: {value}")
        return parsed
    reasoning = policy["reasoning"]
    if reasoning["mode"] != "selectable":
        raise ModelControlPolicyError("reasoning is not selectable for this model")
    if raw not in reasoning["allowed"]:
        raise ModelControlPolicyError(f"reasoning effort {raw or '<empty>'} is not allowed")
    return {"enabled": True, "effort": raw}


def default_reasoning_config(policy: dict | None) -> dict | None:
    if policy is None:
        return None
    reasoning = policy["reasoning"]
    if reasoning["mode"] == "none":
        return {"enabled": False}
    value = reasoning.get("default") or reasoning.get("value")
    return parse_reasoning_effort(value)


def reconcile_reasoning_config(policy: dict | None, current: object) -> dict | None:
    """Keep a valid session value or return the policy's effective default."""
    if policy is None:
        return current if isinstance(current, dict) else None
    reasoning = policy["reasoning"]
    if reasoning["mode"] == "selectable" and isinstance(current, dict):
        value = str(current.get("effort") or "").strip().lower()
        if current.get("enabled") is not False and value in reasoning["allowed"]:
            return {"enabled": True, "effort": value}
    return default_reasoning_config(policy)


def validate_fast_choice(policy: dict | None, enabled: bool) -> None:
    if policy is None:
        return
    fast = policy["fast"]
    if fast["mode"] == "none" and enabled:
        raise ModelControlPolicyError("fast mode is not available for this model")
    if fast["mode"] == "fixed" and enabled is not fast["value"]:
        raise ModelControlPolicyError("fast mode is fixed for this model")


def default_fast_enabled(policy: dict | None) -> bool | None:
    if policy is None:
        return None
    fast = policy["fast"]
    if fast["mode"] == "none":
        return False
    return bool(fast.get("default") if fast["mode"] == "selectable" else fast.get("value"))


def reconcile_fast_enabled(policy: dict | None, current: object) -> bool | None:
    """Keep a selectable session value or return the fixed/default policy."""
    if policy is None:
        return None
    fast = policy["fast"]
    if fast["mode"] == "selectable" and isinstance(current, bool):
        return current
    return default_fast_enabled(policy)
