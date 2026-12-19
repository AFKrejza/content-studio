"""Claude via the Anthropic Messages API.

Three kinds of call: `text`, `parse` (validated Pydantic result) and `research`
(server-side web tools). All go through client.beta.messages.create / .parse,
because LangSmith's wrap_anthropic does not trace beta.messages.stream or
messages.parse.
"""

from __future__ import annotations

from typing import Any, TypeVar

import anthropic
from langsmith.wrappers import wrap_anthropic
from pydantic import BaseModel, ValidationError

from . import config

FALLBACK_BETA = "server-side-fallback-2026-07-01"
MAX_PAUSES = 8
T = TypeVar("T", bound=BaseModel)


class LLMError(RuntimeError):
    """The call failed after the SDK's own retries, or gave no usable answer."""


def block(text: str, cache: bool = False) -> dict:
    """A text block. `cache=True` caches the request up to and including this block."""
    b: dict[str, Any] = {"type": "text", "text": text}
    if cache:
        b["cache_control"] = {"type": "ephemeral"}
    return b


class ClaudeLLM:
    def __init__(self, client: anthropic.Anthropic | None = None):
        # Credentials (ANTHROPIC_API_KEY or an `ant auth login` profile) are found by the SDK.
        self.client = wrap_anthropic(client or anthropic.Anthropic(max_retries=3))
        self._usage: list[dict] = []

    # --- calls --------------------------------------------------------------

    def text(self, agent: str, system: str, content: list[dict]) -> str:
        resp = self._send(self.client.beta.messages.create, agent, system, _user(content))
        return "\n".join(b.text for b in resp.content if b.type == "text").strip()

    def parse(self, agent: str, system: str, content: list[dict], schema: type[T]) -> T:
        resp = self._send(self.client.beta.messages.parse, agent, system, _user(content),
                          output_format=schema)
        if resp.parsed_output is None:
            raise LLMError(f"{agent}: no structured output in the response")
        return resp.parsed_output

    def research(self, agent: str, system: str, content: list[dict], tools: list[dict]) -> list:
        """Run a turn with server tools and return all its content blocks."""
        messages = _user(content)
        blocks: list = []
        for _ in range(MAX_PAUSES):
            resp = self._send(self.client.beta.messages.create, agent, system, messages,
                              tools=tools, cache_control={"type": "ephemeral"})
            blocks += resp.content
            if resp.stop_reason != "pause_turn":
                return blocks
            # Sending the paused turn back unchanged makes the API continue it.
            messages = [*messages, {"role": "assistant", "content": resp.content}]
        raise LLMError(f"{agent}: still not finished after {MAX_PAUSES} pauses")

    def drain_usage(self) -> list[dict]:
        """Usage since the last call, for the graph state."""
        usage, self._usage = self._usage, []
        return usage

    # --- internals ----------------------------------------------------------

    def _send(self, method, agent: str, system: str, messages: list[dict], **extra):
        cfg = config.agent_model(agent)
        kwargs: dict[str, Any] = dict(
            model=cfg.model, max_tokens=config.MAX_TOKENS, system=system, messages=messages,
            timeout=config.REQUEST_TIMEOUT,
            thinking={"type": "adaptive", "display": "summarized"},
            output_config={"effort": cfg.effort}, **extra)
        if "haiku" not in cfg.model:  # Haiku has no server-side refusal fallback
            kwargs.update(betas=[FALLBACK_BETA], fallbacks="default")
        try:
            resp = method(**kwargs)
        except ValidationError as exc:
            raise LLMError(f"{agent}: the answer does not match the schema "
                           f"(possibly cut off at {config.MAX_TOKENS} tokens)") from exc
        except anthropic.AuthenticationError as exc:
            raise LLMError("authentication failed: check ANTHROPIC_API_KEY in .env") from exc
        except anthropic.NotFoundError as exc:
            raise LLMError(f"model {cfg.model!r} not found: {exc.message}") from exc
        except anthropic.BadRequestError as exc:
            raise LLMError(f"{agent}: bad request: {exc.message}") from exc
        except anthropic.RateLimitError as exc:
            raise LLMError("rate limited (after retries); try again later") from exc
        except anthropic.APIStatusError as exc:
            raise LLMError(f"API error {exc.status_code}: {exc.message}") from exc
        except anthropic.APIConnectionError as exc:
            raise LLMError(f"network error: {exc}") from exc
        except TypeError as exc:  # raised by the SDK before sending when no credential is found
            if "authentication" not in str(exc):
                raise
            raise LLMError("no Claude credentials: set ANTHROPIC_API_KEY in .env") from exc

        self._record(agent, cfg.model, resp)
        if resp.stop_reason == "refusal":
            raise LLMError(f"{agent}: the model declined the request")
        if resp.stop_reason == "max_tokens":
            raise LLMError(f"{agent}: the answer was cut off at {config.MAX_TOKENS} tokens")
        return resp

    def _record(self, agent: str, requested: str, resp) -> None:
        u = resp.usage
        tools = getattr(u, "server_tool_use", None)
        self._usage.append({
            "agent": agent,
            "model": resp.model if resp.model in config.PRICES else requested,
            "input": u.input_tokens, "output": u.output_tokens,
            "cache_read": u.cache_read_input_tokens or 0,
            "cache_write": u.cache_creation_input_tokens or 0,
            "searches": (getattr(tools, "web_search_requests", 0) or 0) if tools else 0,
        })


def _user(content: list[dict]) -> list[dict]:
    return [{"role": "user", "content": content}]


def cost_usd(usage: list[dict]) -> float:
    """Estimate from list prices. Models without a known price count as zero."""
    total = 0.0
    for u in usage:
        p_in, p_out, p_read = config.PRICES.get(u["model"], (0, 0, 0))
        total += (u["input"] * p_in + u["cache_write"] * p_in * 1.25
                  + u["cache_read"] * p_read + u["output"] * p_out) / 1_000_000
        total += u["searches"] * config.WEB_SEARCH_PRICE
    return total
