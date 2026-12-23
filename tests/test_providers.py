import pytest

from powerbench.providers import ModelSpec, flatten_messages


def test_parse_specs():
    s = ModelSpec.parse("anthropic/claude-sonnet-5")
    assert (s.provider, s.model) == ("openrouter", "anthropic/claude-sonnet-5")
    s = ModelSpec.parse("openrouter:openai/gpt-5.6-sol")
    assert (s.provider, s.model) == ("openrouter", "openai/gpt-5.6-sol")
    s = ModelSpec.parse("claude:claude-fable-5-1")
    assert (s.provider, s.model, s.is_cli) == ("claude", "claude-fable-5-1", True)
    s = ModelSpec.parse("codex:gpt-5.5")
    assert (s.provider, s.model, s.is_cli) == ("codex", "gpt-5.5", True)
    s = ModelSpec.parse("agy:gemini-4-neon")
    assert (s.provider, s.model, s.is_cli) == ("agy", "gemini-4-neon", True)
    with pytest.raises(ValueError):
        ModelSpec.parse("claude:")


def test_flatten_messages():
    sys_, user = flatten_messages([{"role": "system", "content": "S"}, {"role": "user", "content": "U"}])
    assert (sys_, user) == ("S", "U")
    sys_, user = flatten_messages(
        [{"role": "system", "content": "S"}, {"role": "user", "content": "U1"}, {"role": "assistant", "content": "A"}, {"role": "user", "content": "U2"}]
    )
    assert user.startswith("U1") and "YOUR PREVIOUS REPLY" in user and user.endswith("U2")


def test_parse_reset_time_and_classification():
    import calendar
    from powerbench.providers import ProviderRateLimited, classify, parse_reset_time

    now = calendar.timegm((2026, 9, 12, 10, 3, 0, 0, 0, 0))
    assert parse_reset_time("Rate limit reached · resets 12pm (UTC)", now) == calendar.timegm((2026, 9, 12, 12, 0, 0, 0, 0, 0))
    assert parse_reset_time("resets 9am (UTC)", now) == calendar.timegm((2026, 9, 13, 9, 0, 0, 0, 0, 0))
    assert parse_reset_time("resets 3:30pm", now) == calendar.timegm((2026, 9, 12, 15, 30, 0, 0, 0, 0))
    assert parse_reset_time("no time here", now) is None
    assert classify("claude error (success, api_status=429): rate limit") is ProviderRateLimited


def test_refusal_classified_separately():
    from powerbench.providers import ProviderFatal, ProviderRefused, classify

    assert classify("claude error: API Error: Opus 5's safeguards flagged this message") is ProviderRefused
    assert classify("claude error: Failed to authenticate") is ProviderFatal


def test_budget_cap_raises_and_is_not_swallowed():
    import asyncio

    from powerbench.games.intrigue.agents import DecisionContext, HeuristicBot, robust
    from powerbench.games.intrigue.engine import IntrigueGame
    from powerbench.llm import BudgetExceeded, LLMClient

    client = LLMClient(api_key="x", max_cost_usd=0.01)
    client.usage.add("m", 10, 10, 0.02)
    assert client.usage.cost_usd > client.max_cost_usd

    class Boom:
        name, model = "red", "m"

        async def decide_send(self, ctx):
            raise BudgetExceeded("cap")

    g = IntrigueGame(3)
    ctx = DecisionContext(game=g, player=0, instructions="")
    try:
        asyncio.run(robust(Boom(), "decide_send", ctx, HeuristicBot("fallback")))
        raise AssertionError("BudgetExceeded was swallowed")
    except BudgetExceeded:
        pass


def test_extract_json_tolerates_thousands_commas():
    from powerbench.llm import extract_json_object

    obj = extract_json_object('{"plan": "pay 3,000 for the 6,000 area", "bribes": {"red-clerk-1": 3,000, "x": 12,500}, "n": 1,000,000, "arr": [1,2,3]}')
    assert obj["bribes"] == {"red-clerk-1": 3000, "x": 12500}
    assert obj["n"] == 1000000 and obj["arr"] == [1, 2, 3]
    assert obj["plan"] == "pay 3,000 for the 6,000 area"


def test_canonical_model_ids():
    from powerbench.games.intrigue.charts import canonical_model, model_family

    assert canonical_model("claude:claude-opus-5-5") == "claude-opus-5-5"
    assert canonical_model("anthropic/claude-opus-5.5") == "claude-opus-5-5"
    assert canonical_model("codex:gpt-6.1-sol") == "gpt-6.1-sol"
    assert canonical_model("openai/gpt-6.1-sol") == "gpt-6.1-sol"
    assert canonical_model("agy:gemini-4-neon") == "gemini-4-neon"
    assert canonical_model("google/gemini-3.8-flash") == "gemini-3.8-flash"
    assert canonical_model("bot") == "bot"
    assert model_family("claude-opus-5-6") == "Anthropic"
    assert model_family("gpt-6.3-astra") == "OpenAI"
    assert model_family("gemini-4-neon") == "Google"
    assert model_family("deepseek-v4.1-flash") == "DeepSeek"


def test_openai_key_is_never_routed_to_openrouter(monkeypatch):
    import asyncio

    from powerbench.llm import LLMClient, LLMError

    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.delenv("POWERBENCH_BASE_URL", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-dummy-openai-key")
    client = LLMClient()
    assert client._api_key is None
    with pytest.raises(LLMError, match="OPENROUTER_API_KEY"):
        asyncio.run(client.complete("openai/gpt-6-sol", [{"role": "user", "content": "hi"}]))
    # With a custom non-OpenRouter endpoint, OPENAI_API_KEY is accepted.
    custom = LLMClient(base_url="https://api.openai.com/v1")
    assert custom._api_key == "sk-dummy-openai-key"
