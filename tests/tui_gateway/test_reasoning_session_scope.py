"""Reasoning-effort session scoping in the TUI gateway (desktop backend).

Covers the "desktop reverts thinking to medium after one turn" report:

1. ``_session_info`` must report ``reasoning_effort: "none"`` when reasoning
   is disabled — reporting ``""`` (indistinguishable from "unset") made the
   desktop adopt the empty value after the first turn, wiping its sticky
   "thinking off" pick so every later chat reverted to the default effort.

2. ``config.set key=reasoning`` with a live session must be session-scoped:
   it must NOT rewrite the global ``agent.reasoning_effort`` in config.yaml
   (the desktop model menu applies a per-model preset on every selection,
   which was silently clobbering the user's configured value), and it must
   land on ``create_reasoning_override`` so lazily-built sessions (agent not
   constructed until the first prompt) don't drop the change.

3. ``_load_reasoning_config`` must honor a YAML boolean False
   (``reasoning_effort: false`` / ``off`` / ``no``) as thinking-disabled.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch
import threading

import tui_gateway.server as server
from tui_gateway.server import _session_info


def _agent(reasoning_config):
    return SimpleNamespace(
        reasoning_config=reasoning_config,
        service_tier=None,
        model="glm-5",
        provider="zai",
        session_id="sess-key",
    )


class TestSessionInfoReasoningEffort:
    """Disabled reasoning must be reported as 'none', never ''."""

    def test_disabled_reports_none(self) -> None:
        info = _session_info(_agent({"enabled": False}))
        assert info["reasoning_effort"] == "none"

    def test_enabled_reports_effort(self) -> None:
        info = _session_info(_agent({"enabled": True, "effort": "high"}))
        assert info["reasoning_effort"] == "high"

    def test_unset_reports_empty(self) -> None:
        info = _session_info(_agent(None))
        assert info["reasoning_effort"] == ""


class TestConfigSetReasoningSessionScope:
    """Session-targeted reasoning changes must not touch global config."""

    def _dispatch(self, params: dict) -> dict:
        handler = server._methods["config.set"]
        return handler("rid-1", params)

    def test_session_scoped_set_skips_global_write(self) -> None:
        agent = _agent(None)
        session = {"session_key": "k1", "agent": agent}
        with patch.dict(server._sessions, {"s1": session}, clear=False), \
                patch.object(server, "_write_config_key") as write_key, \
                patch.object(server, "_persist_live_session_runtime"), \
                patch.object(server, "_emit"):
            resp = self._dispatch(
                {"key": "reasoning", "session_id": "s1", "value": "none"}
            )
        assert resp["result"]["value"] == "none"
        assert agent.reasoning_config == {"enabled": False}
        write_key.assert_not_called()

    def test_session_scoped_set_updates_create_override_for_lazy_session(self) -> None:
        """A pre-build (agent=None) session must keep the change for the
        deferred agent build instead of dropping it."""
        session = {"session_key": "k2", "agent": None}
        with patch.dict(server._sessions, {"s2": session}, clear=False), \
                patch.object(server, "_write_config_key") as write_key:
            resp = self._dispatch(
                {"key": "reasoning", "session_id": "s2", "value": "high"}
            )
        assert resp["result"]["value"] == "high"
        assert session["create_reasoning_override"] == {
            "enabled": True,
            "effort": "high",
        }
        write_key.assert_not_called()

    def test_no_session_persists_globally(self) -> None:
        with patch.object(server, "_write_config_key") as write_key:
            resp = self._dispatch({"key": "reasoning", "value": "low"})
        assert resp["result"]["value"] == "low"
        write_key.assert_called_once_with("agent.reasoning_effort", "low")

    def test_unknown_value_rejected(self) -> None:
        resp = self._dispatch({"key": "reasoning", "value": "bogus"})
        assert "error" in resp

    def test_stale_nonempty_session_id_fails_before_global_fallback(self) -> None:
        with patch.dict(server._sessions, {}, clear=True), \
                patch.object(server, "_write_config_key") as write_key:
            resp = self._dispatch(
                {"key": "reasoning", "session_id": "stale", "value": "low"}
            )
        assert resp["error"]["code"] == 4006
        write_key.assert_not_called()

    def test_active_turn_rejects_effort_change_without_mutation(self) -> None:
        agent = _agent({"enabled": True, "effort": "high"})
        session = {"session_key": "k3", "agent": agent, "running": True}
        with patch.dict(server._sessions, {"s3": session}, clear=True), \
                patch.object(server, "_write_config_key") as write_key:
            resp = self._dispatch(
                {"key": "reasoning", "session_id": "s3", "value": "low"}
            )
        assert resp["error"]["code"] == 4009
        assert agent.reasoning_config == {"enabled": True, "effort": "high"}
        write_key.assert_not_called()

    def test_valid_session_fast_is_scoped_and_never_writes_global_config(self) -> None:
        agent = _agent(None)
        agent.service_tier = None
        agent.request_overrides = {}
        session = {"session_key": "k4", "agent": agent, "running": False}
        with patch.dict(server._sessions, {"s4": session}, clear=True), \
                patch.object(server, "_write_config_key") as write_key, \
                patch.object(server, "_persist_live_session_runtime"), \
                patch.object(server, "_emit"), \
                patch("hermes_cli.models.resolve_fast_mode_overrides", return_value={"service_tier": "priority"}):
            resp = self._dispatch(
                {"key": "fast", "session_id": "s4", "value": "fast"}
            )
        assert resp["result"]["value"] == "fast"
        assert agent.service_tier == "priority"
        write_key.assert_not_called()

    def test_managed_global_reasoning_write_is_rejected(self) -> None:
        with patch.dict(server._sessions, {}, clear=True), \
                patch("hermes_cli.config.is_managed", return_value=True), \
                patch.object(server, "_write_config_key") as write_key:
            resp = self._dispatch({"key": "reasoning", "value": "low"})
        assert resp["error"]["code"] == 4006
        write_key.assert_not_called()


class TestLoadReasoningConfigYamlBoolean:
    """YAML `reasoning_effort: false` means disabled, not default."""

    def test_boolean_false_disables(self) -> None:
        with patch.object(
            server, "_load_cfg", return_value={"agent": {"reasoning_effort": False}}
        ):
            assert server._load_reasoning_config() == {"enabled": False}

    def test_string_false_disables(self) -> None:
        with patch.object(
            server, "_load_cfg", return_value={"agent": {"reasoning_effort": "false"}}
        ):
            assert server._load_reasoning_config() == {"enabled": False}

    def test_unset_returns_default(self) -> None:
        with patch.object(server, "_load_cfg", return_value={"agent": {}}):
            assert server._load_reasoning_config() is None


class TestStructuredSessionControls:
    @staticmethod
    def _config() -> dict:
        return {
            "model": {
                "provider": "custom:helix-gpt-5.5",
                "default": "gpt-5.5",
            },
            "agent": {"reasoning_effort": "high"},
            "providers": {
                "helix-gpt-5.5": {
                    "models": {
                        "gpt-5.5": {
                            "session_controls": {
                                "reasoning": {
                                    "mode": "selectable",
                                    "allowed": ["low", "medium", "high"],
                                    "default": "high",
                                },
                                "fast": {"mode": "none"},
                            }
                        }
                    }
                }
            },
        }

    def test_session_create_uses_high_default_and_rejects_off(self) -> None:
        handler = server._methods["session.create"]
        with patch.object(server, "_load_cfg", return_value=self._config()), \
                patch.object(server, "_enable_gateway_prompts"), \
                patch.object(server, "_schedule_agent_build"), \
                patch.object(server, "_schedule_session_cap_enforcement"), \
                patch.object(server, "_claim_active_session_slot", return_value=(None, None)), \
                patch.dict(server._sessions, {}, clear=True):
            rejected = handler(
                "r1",
                {
                    "model": "gpt-5.5",
                    "provider": "helix-gpt-5.5",
                    "reasoning_effort": "none",
                },
            )
            assert rejected["error"]["code"] == 4002
            assert server._sessions == {}

            accepted = handler(
                "r2",
                {"model": "gpt-5.5", "provider": "helix-gpt-5.5"},
            )
            session = server._sessions[accepted["result"]["session_id"]]
            assert session["create_reasoning_override"] == {
                "enabled": True,
                "effort": "high",
            }
            assert session["create_service_tier_override"] == "normal"

    def test_session_create_applies_fixed_fast_default(self) -> None:
        config = self._config()
        controls = config["providers"]["helix-gpt-5.5"]["models"]["gpt-5.5"][
            "session_controls"
        ]
        controls["fast"] = {
            "mode": "fixed",
            "value": True,
            "label": "Fast fixed",
        }
        config["agent"]["service_tier"] = "priority"
        handler = server._methods["session.create"]
        with patch.object(server, "_load_cfg", return_value=config), patch.object(
            server, "_enable_gateway_prompts"
        ), patch.object(server, "_schedule_agent_build"), patch.object(
            server, "_schedule_session_cap_enforcement"
        ), patch.object(
            server, "_claim_active_session_slot", return_value=(None, None)
        ), patch.dict(server._sessions, {}, clear=True):
            accepted = handler(
                "r-fixed-fast",
                {"model": "gpt-5.5", "provider": "helix-gpt-5.5"},
            )
            session = server._sessions[accepted["result"]["session_id"]]
            assert session["create_service_tier_override"] == "priority"

    def test_lazy_agent_publication_reconciles_latest_effort(self) -> None:
        build_entered = threading.Event()
        release_build = threading.Event()
        ready = threading.Event()
        session = {
            "agent": None,
            "agent_error": None,
            "agent_ready": ready,
            "running": False,
            "session_key": "lazy-key",
            "create_reasoning_override": {"enabled": True, "effort": "medium"},
        }

        def fake_make_agent(*_args, **_kwargs):
            build_entered.set()
            release_build.wait(timeout=2)
            return _agent({"enabled": True, "effort": "medium"})

        class FakeWorker:
            def __init__(self, *_args, **_kwargs):
                pass

        with patch.dict(server._sessions, {"lazy": session}, clear=True), \
                patch.object(server, "_make_agent", side_effect=fake_make_agent), \
                patch.object(server, "_set_session_context", return_value=[]), \
                patch.object(server, "_clear_session_context"), \
                patch.object(server, "_SlashWorker", FakeWorker), \
                patch.object(server, "_attach_worker"), \
                patch.object(server, "_wire_callbacks"), \
                patch.object(server, "_start_notification_poller", return_value=None), \
                patch.object(server, "_notify_session_boundary"), \
                patch.object(server, "_session_info", return_value={}), \
                patch.object(server, "_probe_config_health", return_value=""), \
                patch.object(server, "_schedule_mcp_late_refresh"), \
                patch.object(server, "_emit"), \
                patch("tools.approval.register_gateway_notify"), \
                patch("tools.approval.load_permanent_allowlist"):
            server._start_agent_build("lazy", session)
            assert build_entered.wait(timeout=1)
            response = server._methods["config.set"](
                "r3",
                {"key": "reasoning", "session_id": "lazy", "value": "high"},
            )
            assert response["result"]["value"] == "high"
            release_build.set()
            assert ready.wait(timeout=2)
            assert session["agent"].reasoning_config == {
                "enabled": True,
                "effort": "high",
            }

    def test_lazy_agent_publication_reconciles_latest_model(self) -> None:
        build_entered = threading.Event()
        release_build = threading.Event()
        ready = threading.Event()

        class Agent:
            model = "old-model"
            provider = "old-provider"
            reasoning_config = None
            service_tier = None
            request_overrides = {}

            def switch_model(self, **kwargs) -> None:
                self.model = kwargs["new_model"]
                self.provider = kwargs["new_provider"]

        session = {
            "agent": None,
            "agent_error": None,
            "agent_ready": ready,
            "running": False,
            "session_key": "lazy-model-key",
            "model_override": {"model": "old-model", "provider": "old-provider"},
        }

        def fake_make_agent(*_args, **_kwargs):
            build_entered.set()
            release_build.wait(timeout=2)
            return Agent()

        class FakeWorker:
            def __init__(self, *_args, **_kwargs):
                pass

        with patch.dict(server._sessions, {"lazy-model": session}, clear=True), patch.object(
            server, "_make_agent", side_effect=fake_make_agent
        ), patch.object(server, "_set_session_context", return_value=[]), patch.object(
            server, "_clear_session_context"
        ), patch.object(server, "_SlashWorker", FakeWorker), patch.object(
            server, "_attach_worker"
        ), patch.object(server, "_wire_callbacks"), patch.object(
            server, "_start_notification_poller", return_value=None
        ), patch.object(server, "_notify_session_boundary"), patch.object(
            server, "_session_info", return_value={}
        ), patch.object(server, "_probe_config_health", return_value=""), patch.object(
            server, "_schedule_mcp_late_refresh"
        ), patch.object(server, "_emit"), patch(
            "tools.approval.register_gateway_notify"
        ), patch("tools.approval.load_permanent_allowlist"):
            server._start_agent_build("lazy-model", session)
            assert build_entered.wait(timeout=1)
            with session.setdefault("agent_build_lock", threading.Lock()):
                session["model_override"] = {
                    "model": "new-model",
                    "provider": "new-provider",
                    "base_url": "http://127.0.0.1:4000/v1",
                    "api_key": "key",
                    "api_mode": "chat_completions",
                }
            release_build.set()
            assert ready.wait(timeout=2)
            assert session["agent"].model == "new-model"
            assert session["agent"].provider == "new-provider"

    def test_model_switch_uses_resolved_provider_policy(self) -> None:
        class Agent:
            model = "old-model"
            provider = "old-provider"
            base_url = ""
            api_key = ""
            reasoning_config = {"enabled": True, "effort": "low"}
            service_tier = "priority"
            request_overrides = {"service_tier": "priority"}

            def switch_model(self, **kwargs) -> None:
                self.model = kwargs["new_model"]
                self.provider = kwargs["new_provider"]

        result = SimpleNamespace(
            success=True,
            error_message="",
            warning_message="",
            new_model="fixed-model",
            target_provider="fixed-provider",
            base_url="http://127.0.0.1:4000/v1",
            api_key="key",
            api_mode="chat_completions",
        )
        config = {
            "model": {"provider": "custom:old-provider", "default": "old-model"},
            "agent": {"reasoning_effort": "low"},
            "providers": {
                "fixed-provider": {
                    "models": {
                        "fixed-model": {
                            "session_controls": {
                                "reasoning": {
                                    "mode": "fixed",
                                    "value": "high",
                                    "label": "Router fixed",
                                },
                                "fast": {"mode": "none"},
                            }
                        }
                    }
                }
            },
        }
        session = {"agent": Agent(), "session_key": "switch-key", "history": []}

        with patch(
            "hermes_cli.model_switch.parse_model_flags",
            return_value=("fixed-model", "", False, False, True),
        ), patch(
            "hermes_cli.model_switch.resolve_persist_behavior", return_value=False
        ), patch(
            "hermes_cli.model_switch.switch_model", return_value=result
        ), patch(
            "hermes_cli.config.load_config", return_value=config
        ), patch.object(server, "_restart_slash_worker"), patch.object(
            server, "_persist_live_session_runtime"
        ), patch.object(server, "_persist_live_session_system_prompt"), patch.object(
            server, "_append_model_switch_marker"
        ), patch.object(server, "_emit"):
            response = server._apply_model_switch(
                "switch", session, "fixed-model", confirm_expensive_model=True
            )

        assert response["value"] == "fixed-model"
        assert session["agent"].provider == "fixed-provider"
        assert session["agent"].reasoning_config == {
            "enabled": True,
            "effort": "high",
        }
        assert session["agent"].service_tier is None
        assert session["create_service_tier_override"] == "normal"
