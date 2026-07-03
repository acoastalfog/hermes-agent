"""Tests for gateway /fast support and Priority Processing routing."""

import sys
import threading
import types
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import yaml

import gateway.run as gateway_run
from gateway.config import Platform
from gateway.platforms.base import MessageEvent
from gateway.session import SessionSource


class _CapturingAgent:
    last_init = None
    last_run = None

    def __init__(self, *args, **kwargs):
        type(self).last_init = dict(kwargs)
        self.tools = []

    def run_conversation(
        self,
        user_message,
        conversation_history=None,
        task_id=None,
        persist_user_message=None,
        persist_user_timestamp=None,
    ):
        type(self).last_run = {
            "user_message": user_message,
            "conversation_history": conversation_history,
            "task_id": task_id,
            "persist_user_message": persist_user_message,
            "persist_user_timestamp": persist_user_timestamp,
        }
        return {
            "final_response": "ok",
            "messages": [],
            "api_calls": 1,
            "completed": True,
        }


def _install_fake_agent(monkeypatch):
    fake_run_agent = types.ModuleType("run_agent")
    fake_run_agent.AIAgent = _CapturingAgent
    monkeypatch.setitem(sys.modules, "run_agent", fake_run_agent)


def _make_runner():
    runner = object.__new__(gateway_run.GatewayRunner)
    runner.adapters = {}
    runner._ephemeral_system_prompt = ""
    runner._prefill_messages = []
    runner._reasoning_config = None
    runner._service_tier = None
    runner._provider_routing = {}
    runner._fallback_model = None
    runner._running_agents = {}
    runner._pending_model_notes = {}
    runner._session_db = None
    runner._agent_cache = {}
    runner._agent_cache_lock = threading.Lock()
    runner._session_model_overrides = {}
    runner._session_reasoning_overrides = {}
    runner._session_service_tier_overrides = {}
    runner._evict_cached_agent = lambda session_key: None
    runner.hooks = SimpleNamespace(loaded_hooks=False)
    runner.config = SimpleNamespace(streaming=None)
    runner.session_store = SimpleNamespace(
        get_or_create_session=lambda source: SimpleNamespace(session_id="session-1"),
        load_transcript=lambda session_id: [],
    )
    runner._get_or_create_gateway_honcho = lambda session_key: (None, None)
    runner._enrich_message_with_vision = AsyncMock(return_value="ENRICHED")
    return runner


def _make_source() -> SessionSource:
    return SessionSource(
        platform=Platform.TELEGRAM,
        chat_id="12345",
        chat_type="dm",
        user_id="user-1",
    )


def _make_event(text: str) -> MessageEvent:
    return MessageEvent(text=text, source=_make_source(), message_id="m1")


def test_turn_route_injects_priority_processing_without_changing_runtime():
    runner = _make_runner()
    runner._service_tier = "priority"
    runtime_kwargs = {
        "api_key": "***",
        "base_url": "https://openrouter.ai/api/v1",
        "provider": "openrouter",
        "api_mode": "chat_completions",
        "command": None,
        "args": [],
        "credential_pool": None,
    }

    route = gateway_run.GatewayRunner._resolve_turn_agent_config(runner, "hi", "gpt-5.4", runtime_kwargs)

    assert route["runtime"]["provider"] == "openrouter"
    assert route["runtime"]["api_mode"] == "chat_completions"
    assert route["request_overrides"] == {"service_tier": "priority"}


def test_turn_route_skips_priority_processing_for_unsupported_models():
    runner = _make_runner()
    runner._service_tier = "priority"
    runtime_kwargs = {
        "api_key": "***",
        "base_url": "https://openrouter.ai/api/v1",
        "provider": "openrouter",
        "api_mode": "chat_completions",
        "command": None,
        "args": [],
        "credential_pool": None,
    }

    route = gateway_run.GatewayRunner._resolve_turn_agent_config(runner, "hi", "gpt-5.3-codex", runtime_kwargs)

    assert route["request_overrides"] == {}


@pytest.mark.asyncio
async def test_handle_fast_command_is_session_local(monkeypatch, tmp_path):
    runner = _make_runner()

    monkeypatch.setattr(gateway_run, "_hermes_home", tmp_path)
    monkeypatch.setattr(gateway_run, "_load_gateway_config", lambda: {})
    monkeypatch.setattr(gateway_run, "_resolve_gateway_model", lambda config=None: "gpt-5.4")

    response = await runner._handle_fast_command(_make_event("/fast fast"))

    assert "FAST" in response
    session_key = runner._session_key_for_source(_make_source())
    assert runner._session_service_tier_overrides == {session_key: "priority"}
    assert runner._service_tier is None
    assert not (tmp_path / "config.yaml").exists()


@pytest.mark.asyncio
async def test_fast_override_does_not_leak_to_another_session(monkeypatch):
    runner = _make_runner()
    monkeypatch.setattr(gateway_run, "_load_gateway_config", lambda: {})
    monkeypatch.setattr(
        gateway_run, "_resolve_gateway_model", lambda config=None: "gpt-5.4"
    )

    await runner._handle_fast_command(_make_event("/fast fast"))

    first = runner._session_key_for_source(_make_source())
    second = first.replace(":12345", ":67890")
    assert runner._resolve_session_service_tier(first) == "priority"
    assert runner._resolve_session_service_tier(second) is None


@pytest.mark.asyncio
async def test_fast_uses_the_active_session_model_for_legacy_capability(monkeypatch):
    runner = _make_runner()
    session_key = runner._session_key_for_source(_make_source())
    runner._session_model_overrides[session_key] = {
        "model": "gpt-5.4",
        "provider": "openai",
    }
    monkeypatch.setattr(gateway_run, "_load_gateway_config", lambda: {})
    monkeypatch.setattr(
        gateway_run,
        "_resolve_gateway_model",
        lambda config=None: "gpt-5.3-codex",
    )

    response = await runner._handle_fast_command(_make_event("/fast fast"))

    assert "FAST" in response
    assert runner._session_service_tier_overrides[session_key] == "priority"


def test_model_switch_reconciles_declared_reasoning_and_fast(monkeypatch):
    runner = _make_runner()
    session_key = runner._session_key_for_source(_make_source())
    runner._session_reasoning_overrides[session_key] = {
        "enabled": True,
        "effort": "high",
    }
    cfg = {
        "providers": {
            "candidate": {
                "models": {
                    "fixed-model": {
                        "session_controls": {
                            "reasoning": {
                                "mode": "fixed",
                                "value": "low",
                                "label": "Fixed Low",
                            },
                            "fast": {
                                "mode": "fixed",
                                "value": True,
                                "label": "Fast route",
                            },
                        }
                    }
                }
            }
        }
    }
    monkeypatch.setattr(gateway_run, "_load_gateway_runtime_config", lambda: cfg)

    controls = runner._reconciled_session_model_controls(
        session_key,
        provider="candidate",
        model="fixed-model",
    )
    agent = SimpleNamespace(reasoning_config=None, service_tier=None)
    runner._apply_reconciled_session_model_controls(
        session_key,
        controls,
        agent=agent,
    )

    assert agent.reasoning_config == {"enabled": True, "effort": "low"}
    assert agent.service_tier == "priority"
    assert runner._session_reasoning_overrides[session_key] == agent.reasoning_config
    assert runner._session_service_tier_overrides[session_key] == "priority"


@pytest.mark.asyncio
async def test_structured_policy_rejects_fast_without_config_mutation(monkeypatch, tmp_path):
    runner = _make_runner()
    cfg = {
        "model": {"provider": "custom:helix-gpt-5.5", "default": "gpt-5.5"},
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
    config_path = tmp_path / "config.yaml"
    config_path.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    before = config_path.read_bytes()
    monkeypatch.setattr(gateway_run, "_hermes_home", tmp_path)
    monkeypatch.setattr(gateway_run, "_load_gateway_config", lambda: cfg)
    monkeypatch.setattr(gateway_run, "_load_gateway_runtime_config", lambda: cfg)
    monkeypatch.setattr(gateway_run, "_resolve_gateway_model", lambda config=None: "gpt-5.5")

    response = await runner._handle_fast_command(_make_event("/fast fast"))

    assert "only available" in response.lower()
    assert runner._service_tier is None
    assert config_path.read_bytes() == before


@pytest.mark.asyncio
async def test_run_agent_passes_priority_processing_to_gateway_agent(monkeypatch, tmp_path):
    _install_fake_agent(monkeypatch)
    runner = _make_runner()

    (tmp_path / "config.yaml").write_text("agent:\n  service_tier: fast\n", encoding="utf-8")
    monkeypatch.setattr(gateway_run, "_hermes_home", tmp_path)
    monkeypatch.setattr(gateway_run, "_env_path", tmp_path / ".env")
    monkeypatch.setattr(gateway_run, "load_dotenv", lambda *args, **kwargs: None)
    monkeypatch.setattr(gateway_run, "_load_gateway_config", lambda: {})
    # ``_load_service_tier`` was refactored to call ``_load_gateway_runtime_config``
    # (which wraps ``_load_gateway_config`` plus env-expansion).  Since the test
    # stubs ``_load_gateway_config`` to ``{}``, also stub the runtime wrapper
    # directly so the priority routing assertions still exercise the live tier.
    monkeypatch.setattr(
        gateway_run,
        "_load_gateway_runtime_config",
        lambda: {"agent": {"service_tier": "fast"}},
    )
    monkeypatch.setattr(gateway_run, "_resolve_gateway_model", lambda config=None: "gpt-5.4")
    monkeypatch.setattr(
        gateway_run,
        "_resolve_runtime_agent_kwargs",
        lambda: {
            "provider": "openrouter",
            "api_mode": "chat_completions",
            "base_url": "https://openrouter.ai/api/v1",
            "api_key": "***",
        },
    )

    import hermes_cli.tools_config as tools_config
    monkeypatch.setattr(tools_config, "_get_platform_tools", lambda user_config, platform_key: {"core"})

    _CapturingAgent.last_init = None
    result = await runner._run_agent(
        message="hi",
        context_prompt="",
        history=[],
        source=_make_source(),
        session_id="session-1",
        session_key="agent:main:telegram:dm:12345",
    )

    assert result["final_response"] == "ok"
    assert _CapturingAgent.last_init["service_tier"] == "priority"
    assert _CapturingAgent.last_init["request_overrides"] == {"service_tier": "priority"}
