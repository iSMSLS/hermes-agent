"""MiniMax OAuth auxiliary routing tests.

MiniMax OAuth is the main model route for low-cost profiles.  Auxiliary tasks
(compression, title generation, skills hub, monitor, etc.) must resolve the
same OAuth-backed Anthropic-compatible endpoint instead of falling through to
"unsupported oauth_external" or accidentally mixing MiniMax-M3 with Codex.
"""

from types import SimpleNamespace


def test_resolve_provider_client_supports_minimax_oauth(monkeypatch):
    import agent.auxiliary_client as aux

    token_provider = lambda: "fresh-token"
    calls = {}

    def fake_runtime_credentials(*, as_token_provider=False):
        calls["as_token_provider"] = as_token_provider
        return {
            "provider": "minimax-oauth",
            "api_key": token_provider,
            "base_url": "https://api.minimax.io/anthropic/",
            "source": "oauth",
        }

    fake_real_client = SimpleNamespace(messages=SimpleNamespace(create=lambda **_: None))

    def fake_build_anthropic_client(api_key, base_url):
        calls["api_key"] = api_key
        calls["base_url"] = base_url
        return fake_real_client

    monkeypatch.setattr(
        "hermes_cli.auth.resolve_minimax_oauth_runtime_credentials",
        fake_runtime_credentials,
    )
    monkeypatch.setattr(
        "agent.anthropic_adapter.build_anthropic_client",
        fake_build_anthropic_client,
    )

    client, model = aux.resolve_provider_client(
        "minimax-oauth",
        model="MiniMax-M3",
    )

    assert model == "MiniMax-M3"
    assert isinstance(client, aux.AnthropicAuxiliaryClient)
    assert client.base_url == "https://api.minimax.io/anthropic"
    assert client.api_key == "minimax-oauth-token-provider"
    assert calls["as_token_provider"] is True
    assert calls["api_key"] is token_provider
    assert calls["base_url"] == "https://api.minimax.io/anthropic"


def test_resolve_provider_client_minimax_oauth_missing_credentials_returns_none(monkeypatch):
    import agent.auxiliary_client as aux

    def fake_runtime_credentials(*, as_token_provider=False):
        raise RuntimeError("not logged in")

    monkeypatch.setattr(
        "hermes_cli.auth.resolve_minimax_oauth_runtime_credentials",
        fake_runtime_credentials,
    )

    client, model = aux.resolve_provider_client("minimax-oauth", model="MiniMax-M3")

    assert client is None
    assert model is None
