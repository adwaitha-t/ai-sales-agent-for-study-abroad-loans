"""Thin, observable wrapper around the Google Gemini API (google-genai SDK).

- The rest of the app keeps one provider-neutral message format:
    {"role": "user"|"assistant"|"system", "content": str | [blocks]}
  with blocks {"type":"text"}, {"type":"tool_use", id, name, input}, {"type":"tool_result", tool_use_id, content, is_error}.
  This module translates it to Gemini `contents` on every call. Mid-conversation "system" messages become
  clearly labelled operator notes inside the user turn (Gemini has no system role inside contents).
- Model turns are stored with the raw Gemini parts (`_gpart`) and replayed unchanged, so thought
  signatures survive multi-step function calling (Gemini 3+ rejects calls whose signatures were dropped).
- Model chain: primary -> fallback. The SDK retries transient errors; we then move to the next model on
  connection errors, timeouts, 429/5xx, safety blocks, or an unknown/retired model id (404).
- Every attempt is logged to llm_calls with tokens, latency and cost (feeds the AI-ops report).
- Chaos switches (settings table) simulate a primary-model outage or a total outage for the demo.
- LLM_MODE=mock gives an offline stand-in so the whole app runs without credentials.
"""
import json
import time
import uuid
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

from . import config, db


class LLMUnavailable(Exception):
    pass


class SimulatedOutage(Exception):
    pass


class Blocked(Exception):
    pass


@dataclass
class LLMResult:
    content: list[Any]            # SimpleNamespace blocks: type=text|tool_use
    stop_reason: str              # end_turn | tool_use | max_tokens
    model: str
    latency_ms: int
    cost_usd: float
    is_fallback: bool = False
    usage: dict = field(default_factory=dict)

    @property
    def text(self) -> str:
        return "".join(getattr(b, "text", "") for b in self.content if getattr(b, "type", "") == "text").strip()

    def content_dicts(self) -> list[dict]:
        return [{k: v for k, v in vars(b).items() if v is not None} for b in self.content]


def block(**kw) -> SimpleNamespace:
    return SimpleNamespace(**kw)


_client = None


def client():
    global _client
    if _client is None:
        from google import genai
        from google.genai import types
        _client = genai.Client(api_key=config.GEMINI_API_KEY or None, http_options=types.HttpOptions(
            timeout=int(config.LLM_TIMEOUT_S * 1000),
            retry_options=types.HttpRetryOptions(attempts=3, http_status_codes=[408, 429, 500, 502, 503, 504])))
    return _client


def cost(model: str, usage: dict) -> float:
    p_in, p_out, p_cached = config.PRICES.get(model, config.PRICES["_default"])
    uncached = max(0, usage.get("input_tokens", 0) - usage.get("cache_read", 0))
    return (uncached * p_in + usage.get("cache_read", 0) * p_cached + usage.get("output_tokens", 0) * p_out) / 1_000_000


def _log(lead_id, purpose, model, usage, latency_ms, ok, error=None, is_fallback=False) -> float:
    c = cost(model, usage) if ok else 0.0
    db.x("INSERT INTO llm_calls(lead_id,purpose,model,input_tokens,output_tokens,cache_read,cache_write,latency_ms,"
         "cost_usd,ok,error,is_fallback,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
         (lead_id, purpose, model, usage.get("input_tokens", 0), usage.get("output_tokens", 0),
          usage.get("cache_read", 0), 0, latency_ms, c, int(ok), (error or "")[:500], int(is_fallback), db.iso()))
    return c


# ----------------------------------------------------------------------------- format translation

def _to_contents(messages: list[dict]):
    from google.genai import types
    names: dict[str, tuple[str, str | None]] = {}   # our tool_use id -> (function name, gemini call id)
    contents: list[types.Content] = []

    def add(role: str, parts: list):
        if not parts:
            return
        if contents and contents[-1].role == role:
            contents[-1].parts.extend(parts)
        else:
            contents.append(types.Content(role=role, parts=parts))

    for m in messages:
        role, content = m["role"], m["content"]
        if role == "system":
            add("user", [types.Part(text=f"[Operator note — internal context, not written by the customer]\n{content}")])
            continue
        if isinstance(content, str):
            add("model" if role == "assistant" else "user", [types.Part(text=content)])
            continue
        parts = []
        for b in content:
            t = b.get("type")
            if role == "assistant":
                if t == "tool_use":
                    names[b["id"]] = (b["name"], b.get("call_id"))
                if b.get("_gpart"):
                    parts.append(types.Part.model_validate(b["_gpart"]))
                elif t == "text":
                    parts.append(types.Part(text=b["text"]))
                elif t == "tool_use":
                    parts.append(types.Part(function_call=types.FunctionCall(name=b["name"], args=b.get("input") or {})))
            else:
                if t == "text":
                    parts.append(types.Part(text=b["text"]))
                elif t == "tool_result":
                    name, call_id = names.get(b["tool_use_id"], ("unknown_tool", None))
                    try:
                        payload = json.loads(b["content"]) if isinstance(b["content"], str) else b["content"]
                    except json.JSONDecodeError:
                        payload = {"result": b["content"]}
                    if not isinstance(payload, dict):
                        payload = {"result": payload}
                    if b.get("is_error"):
                        payload = {"error": payload}
                    parts.append(types.Part.from_function_response(name=name, response=payload, id=call_id))
        add("model" if role == "assistant" else "user", parts)
    return contents


def _to_tools(tools: list[dict] | None):
    if not tools:
        return None
    from google.genai import types
    decls = [types.FunctionDeclaration(name=t["name"], description=t["description"],
                                       parameters_json_schema=t["input_schema"]) for t in tools]
    return [types.Tool(function_declarations=decls)]


def _from_response(resp) -> tuple[list, str]:
    cands = resp.candidates or []
    if not cands or cands[0].content is None or not cands[0].content.parts:
        fr = str(getattr(cands[0], "finish_reason", "") if cands else getattr(resp, "prompt_feedback", ""))
        if any(k in fr for k in ("SAFETY", "PROHIBITED", "BLOCKLIST", "SPII")) or not cands:
            raise Blocked(f"blocked: {fr}")
        return [block(type="text", text="")], "end_turn"
    blocks, has_call = [], False
    for p in cands[0].content.parts:
        gpart = p.model_dump(mode="json", exclude_none=True)
        if p.function_call:
            has_call = True
            blocks.append(block(type="tool_use", id="call_" + uuid.uuid4().hex[:12], call_id=p.function_call.id,
                                name=p.function_call.name, input=dict(p.function_call.args or {}), _gpart=gpart))
        elif p.text is not None and not p.thought:
            blocks.append(block(type="text", text=p.text, _gpart=gpart))
        else:  # thought / signature-only parts: keep for exact replay, invisible to the app
            blocks.append(block(type="opaque", _gpart=gpart))
    fr = str(cands[0].finish_reason or "")
    stop = "tool_use" if has_call else "max_tokens" if "MAX_TOKENS" in fr else "end_turn"
    return blocks, stop


def _usage(resp) -> dict:
    u = resp.usage_metadata
    if not u:
        return {}
    return {"input_tokens": u.prompt_token_count or 0,
            "output_tokens": (u.candidates_token_count or 0) + (u.thoughts_token_count or 0),
            "cache_read": u.cached_content_token_count or 0}


# ----------------------------------------------------------------------------- main entry point

def call(*, purpose: str, messages: list[dict], system: str | None = None, tools: list | None = None,
         models: list[str] | None = None, max_tokens: int = 4000, effort: str | None = None,
         output_schema: dict | None = None, lead_id: int | None = None) -> LLMResult:
    if config.LLM_MODE == "mock":
        from . import mock_llm
        t0 = time.time()
        if db.flag("chaos_all_down"):
            _log(lead_id, purpose, "mock", {}, 0, False, "simulated total outage")
            raise LLMUnavailable("simulated total outage")
        res = mock_llm.respond(purpose=purpose, messages=messages, tools=tools, output_schema=output_schema)
        latency = int((time.time() - t0) * 1000) + 5
        _log(lead_id, purpose, "mock", {}, latency, True)
        return LLMResult(res["content"], res["stop_reason"], "mock", latency, 0.0)

    from google.genai import errors, types
    chain = models or [config.AGENT_MODEL, config.FALLBACK_MODEL]
    contents = _to_contents(messages)
    last_error = None
    for i, model in enumerate(chain):
        cfg: dict[str, Any] = {"max_output_tokens": max_tokens,
                               "automatic_function_calling": types.AutomaticFunctionCallingConfig(disable=True)}
        if system:
            cfg["system_instruction"] = system
        if tools:
            cfg["tools"] = _to_tools(tools)
        if effort:
            cfg["thinking_config"] = types.ThinkingConfig(thinking_level=effort)
        if output_schema:
            cfg["response_mime_type"] = "application/json"
            cfg["response_json_schema"] = output_schema
        t0 = time.time()
        try:
            if db.flag("chaos_all_down") or (i == 0 and db.flag("chaos_primary_down")):
                raise SimulatedOutage(f"simulated outage of {model}")
            try:
                resp = client().models.generate_content(model=model, contents=contents,
                                                        config=types.GenerateContentConfig(**cfg))
            except errors.ClientError as e:
                # Some models do not accept every thinking level: retry once with the model's default.
                if e.code == 400 and "thinking" in str(e).lower() and "thinking_config" in cfg:
                    cfg.pop("thinking_config")
                    resp = client().models.generate_content(model=model, contents=contents,
                                                            config=types.GenerateContentConfig(**cfg))
                else:
                    raise
            latency = int((time.time() - t0) * 1000)
            usage = _usage(resp)
            blocks, stop = _from_response(resp)
            c = _log(lead_id, purpose, model, usage, latency, True, None, i > 0)
            return LLMResult(blocks, stop, model, latency, c, i > 0, usage)
        except errors.ClientError as e:
            latency = int((time.time() - t0) * 1000)
            if e.code in (404, 408, 429):      # unknown/retired model, timeout, rate limit -> next model
                last_error = f"ClientError {e.code}: {e}"
                _log(lead_id, purpose, model, {}, latency, False, last_error, i > 0)
                db.log_event(lead_id, "llm_failover", {"model": model, "error": last_error[:200], "purpose": purpose})
                continue
            _log(lead_id, purpose, model, {}, latency, False, f"ClientError {e.code}: {e}", i > 0)
            raise LLMUnavailable(f"ClientError {e.code}: {e}") from e   # our request is wrong / bad key
        except Exception as e:  # ServerError, network errors, timeouts, safety blocks, simulated outages
            last_error = f"{type(e).__name__}: {e}"
            _log(lead_id, purpose, model, {}, int((time.time() - t0) * 1000), False, last_error, i > 0)
            db.log_event(lead_id, "llm_failover", {"model": model, "error": last_error[:200], "purpose": purpose})
    raise LLMUnavailable(last_error or "all models failed")


def structured(*, purpose: str, prompt: str, schema: dict, system: str | None = None, model: str | None = None,
               lead_id: int | None = None, max_tokens: int = 4000, effort: str = "low") -> dict:
    """JSON output constrained by a JSON schema (Gemini structured output)."""
    model = model or config.ANALYST_MODEL
    chain = [model] + ([config.FALLBACK_MODEL] if model != config.FALLBACK_MODEL else [])
    res = call(purpose=purpose, messages=[{"role": "user", "content": prompt}], system=system, models=chain,
               max_tokens=max_tokens, effort=effort, output_schema=schema, lead_id=lead_id)
    return json.loads(res.text)
