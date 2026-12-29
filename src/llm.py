"""The only place that talks to the model: bounded, token-counted, errors reduced to a kind."""
import json
import logging
import os
import time
from dataclasses import dataclass

import openai

from src import config

log = logging.getLogger(__name__)
TIMEOUT_S = 60  # the SDK default is 10 minutes
MAX_OUTPUT_TOKENS = 4000  # includes any hidden reasoning tokens


class LLMError(Exception):
    """A failed call, described by a fixed word. SDK messages can echo parts of a key."""

    def __init__(self, kind: str, tokens_in: int = 0, tokens_out: int = 0) -> None:
        super().__init__(kind)
        self.kind, self.tokens_in, self.tokens_out = kind, tokens_in, tokens_out


@dataclass(frozen=True)
class Reply:
    name: str
    args: dict
    tokens_in: int
    tokens_out: int


# Most specific first: a timeout is a subclass of a connection error.
ERROR_KINDS = ((openai.APITimeoutError, "timeout"), (openai.APIConnectionError, "connection"),
               (openai.AuthenticationError, "auth"), (openai.PermissionDeniedError, "auth"),
               (openai.RateLimitError, "rate_limit"), (openai.NotFoundError, "model_not_found"),
               (openai.BadRequestError, "bad_request"), (openai.APIError, "server"))


class OpenAILLM:
    def __init__(self, model: str, api_key: str | None = None) -> None:
        key = api_key or os.environ.get("OPENAI_API_KEY")
        if not model:
            raise LLMError("no_model_configured")
        if not key:
            raise LLMError("no_api_key")
        self.model = model
        self._client = openai.OpenAI(api_key=key, timeout=TIMEOUT_S, max_retries=1)

    def call(self, system: str, user: str, functions: list[dict], force: str | None = None) -> Reply:
        """Ask for exactly one function call and return it parsed."""
        choice = {"type": "function", "function": {"name": force}} if force else "required"
        try:
            response = self._client.chat.completions.create(
                model=self.model,
                messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
                tools=[{"type": "function", "function": f} for f in functions],
                tool_choice=choice, parallel_tool_calls=False,
                max_completion_tokens=MAX_OUTPUT_TOKENS)
        except openai.APIError as e:
            kind = next(kind for cls, kind in ERROR_KINDS if isinstance(e, cls))
            log.warning("model call failed: %s (%s)", kind, getattr(e, "status_code", "-"))
            raise LLMError(kind) from None  # no chained message in any traceback
        used = (response.usage.prompt_tokens, response.usage.completion_tokens)
        calls = response.choices[0].message.tool_calls or []
        try:
            name = calls[0].function.name
            args = json.loads(calls[0].function.arguments)
        except (IndexError, AttributeError, json.JSONDecodeError):
            raise LLMError("malformed", *used) from None
        if name not in {f["name"] for f in functions} or not isinstance(args, dict):
            raise LLMError("malformed", *used)
        return Reply(name, args, *used)


def new_budget() -> dict:
    return {"llm_calls": 0, "tokens_in": 0, "tokens_out": 0, "checks": 0, "malformed": 0,
            "started": time.time()}


def over_budget(budget: dict) -> str | None:
    """Return which limit has been reached, if any."""
    for reason, reached in (
            ("model call limit", budget["llm_calls"] >= config.MAX_LLM_CALLS),
            ("token limit", budget["tokens_in"] + budget["tokens_out"] >= config.MAX_TOKENS),
            ("time limit", time.time() - budget["started"] >= config.DEADLINE_S)):
        if reached:
            return reason
    return None


def ask(llm: OpenAILLM, budget: dict, system: str, user: str, functions: list[dict],
        force: str | None = None) -> Reply:
    """Call within budget, counting usage. A malformed answer is retried once."""
    for attempt in (1, 2):
        reason = over_budget(budget)
        if reason:
            raise LLMError(f"budget: {reason}")
        budget["llm_calls"] += 1
        try:
            reply = llm.call(system, user, functions, force)
        except LLMError as e:
            budget["tokens_in"] += e.tokens_in
            budget["tokens_out"] += e.tokens_out
            budget["malformed"] += e.kind == "malformed"
            if e.kind != "malformed" or attempt == 2:
                raise
            continue
        budget["tokens_in"] += reply.tokens_in
        budget["tokens_out"] += reply.tokens_out
        return reply
