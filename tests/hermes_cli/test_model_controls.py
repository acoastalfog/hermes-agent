"""Structured per-model session-control policy."""

from __future__ import annotations

import pytest

from hermes_cli.model_controls import (
    ModelControlPolicyError,
    default_fast_enabled,
    get_model_control_policy,
    reconcile_fast_enabled,
    validate_reasoning_choice,
)


def _config(controls: object, *, default: str = "high") -> dict:
    return {
        "model": {"provider": "custom:helix-gpt-5.5", "default": "gpt-5.5"},
        "agent": {"reasoning_effort": default},
        "providers": {
            "helix-gpt-5.5": {
                "models": {"gpt-5.5": {"session_controls": controls}},
            }
        },
    }


def test_selectable_policy_is_bound_to_named_provider_and_model() -> None:
    policy = get_model_control_policy(
        _config(
            {
                "reasoning": {
                    "mode": "selectable",
                    "allowed": ["low", "medium", "high"],
                    "default": "high",
                },
                "fast": {"mode": "none"},
            }
        ),
        "custom:helix-gpt-5.5",
        "gpt-5.5",
    )

    assert policy == {
        "reasoning": {
            "mode": "selectable",
            "allowed": ["low", "medium", "high"],
            "default": "high",
        },
        "fast": {"mode": "none"},
    }
    assert validate_reasoning_choice(policy, "low") == {
        "enabled": True,
        "effort": "low",
    }
    with pytest.raises(ModelControlPolicyError, match="not allowed"):
        validate_reasoning_choice(policy, "none")


@pytest.mark.parametrize(
    "controls",
    [
        {},
        {"reasoning": {"mode": "selectable", "allowed": [], "default": "high"}, "fast": {"mode": "none"}},
        {"reasoning": {"mode": "selectable", "allowed": ["low", "low"], "default": "low"}, "fast": {"mode": "none"}},
        {"reasoning": {"mode": "selectable", "allowed": ["low"], "default": "high"}, "fast": {"mode": "none"}},
        {"reasoning": {"mode": "fixed", "allowed": ["high"], "value": "high", "label": "Fixed"}, "fast": {"mode": "none"}},
        {"reasoning": {"mode": "bogus"}, "fast": {"mode": "none"}},
        {"reasoning": {"mode": "none"}},
    ],
)
def test_explicit_malformed_policy_fails_closed(controls: object) -> None:
    with pytest.raises(ModelControlPolicyError):
        get_model_control_policy(
            _config(controls), "helix-gpt-5.5", "gpt-5.5"
        )


def test_default_must_match_active_profile_reasoning_default() -> None:
    with pytest.raises(ModelControlPolicyError, match="agent.reasoning_effort"):
        get_model_control_policy(
            _config(
                {
                    "reasoning": {
                        "mode": "selectable",
                        "allowed": ["low", "medium", "high"],
                        "default": "high",
                    },
                    "fast": {"mode": "none"},
                },
                default="medium",
            ),
            "helix-gpt-5.5",
            "gpt-5.5",
        )


def test_fast_default_must_match_active_profile_service_tier() -> None:
    cfg = _config(
        {
            "reasoning": {
                "mode": "selectable",
                "allowed": ["low", "medium", "high"],
                "default": "high",
            },
            "fast": {"mode": "none"},
        }
    )
    cfg["agent"]["service_tier"] = "fast"

    with pytest.raises(ModelControlPolicyError, match="agent.service_tier"):
        get_model_control_policy(cfg, "helix-gpt-5.5", "gpt-5.5")


def test_fixed_fast_policy_supplies_and_reconciles_its_value() -> None:
    cfg = _config(
        {
            "reasoning": {"mode": "fixed", "value": "high", "label": "Fixed"},
            "fast": {"mode": "fixed", "value": True, "label": "Fast fixed"},
        }
    )
    cfg["agent"]["service_tier"] = "priority"
    policy = get_model_control_policy(cfg, "helix-gpt-5.5", "gpt-5.5")

    assert default_fast_enabled(policy) is True
    assert reconcile_fast_enabled(policy, False) is True


def test_absent_policy_preserves_legacy_behavior() -> None:
    cfg = _config(None)
    del cfg["providers"]["helix-gpt-5.5"]["models"]["gpt-5.5"]["session_controls"]
    assert get_model_control_policy(cfg, "helix-gpt-5.5", "gpt-5.5") is None
