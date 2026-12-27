"""LLM provider adapters (Google Gemini, Groq/OpenAI-compatible) for Genie's tool loop."""
from __future__ import annotations

import base64
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

from app.config import get_settings


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]
    thought_signature: str | None = None


@dataclass
class LLMResponse:
    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    estimated_cost_usd: float = 0.0
    model: str = ""


class LLMClient(Protocol):
    async def generate(
        self,
        *,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> LLMResponse: ...


def _sanitize_schema_for_gemini(schema: Any) -> Any:
    """Strip JSON Schema keys Gemini function_declarations sometimes rejects."""
    if isinstance(schema, list):
        return [_sanitize_schema_for_gemini(x) for x in schema]
    if not isinstance(schema, dict):
        return schema

    # Collapse simple anyOf [T, null] into nullable T
    if "anyOf" in schema and isinstance(schema["anyOf"], list):
        non_null = [s for s in schema["anyOf"] if isinstance(s, dict) and s.get("type") != "null"]
        if len(non_null) == 1:
            merged = dict(non_null[0])
            if "description" in schema:
                merged.setdefault("description", schema["description"])
            return _sanitize_schema_for_gemini(merged)

    blocked_keys = {"$schema", "$defs", "additionalProperties", "title", "default", "examples"}
    out: dict[str, Any] = {}
    for k, v in schema.items():
        if k in blocked_keys:
            continue
        out[k] = _sanitize_schema_for_gemini(v)
    return out


class GeminiLLMClient:
    """Google Gemini client using the official google-genai SDK."""

    # Approximate public pricing for gemini-2.5-flash (USD per 1M tokens)
    _INPUT_COST_PER_M = 0.15
    _OUTPUT_COST_PER_M = 0.60

    def __init__(self, api_key: str, model: str = "gemini-3.5-flash-lite") -> None:
        from google import genai

        self._genai = genai
        self.model = model
        self.client = genai.Client(api_key=api_key)

    async def generate(
        self,
        *,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> LLMResponse:
        from google.genai import types

        func_decls = []
        for t in tools:
            schema = _sanitize_schema_for_gemini(t.get("inputSchema") or {"type": "object", "properties": {}})
            func_decls.append(
                types.FunctionDeclaration(
                    name=t["name"],
                    description=t.get("description", ""),
                    parameters=schema,
                )
            )

        contents: list[types.Content] = []
        for msg in messages:
            role = msg["role"]
            if role == "user":
                contents.append(types.Content(role="user", parts=[types.Part.from_text(text=str(msg.get("content", "")))]))
            elif role == "assistant":
                parts: list[types.Part] = []
                if msg.get("content"):
                    parts.append(types.Part.from_text(text=str(msg["content"])))
                for tc in msg.get("tool_calls", []) or []:
                    sig_b64 = tc.get("thought_signature")
                    if sig_b64:
                        sig_bytes = base64.b64decode(sig_b64.encode("ascii")) if isinstance(sig_b64, str) else sig_b64
                        parts.append(
                            types.Part(
                                function_call=types.FunctionCall(
                                    name=tc["name"],
                                    args=tc.get("arguments") or {},
                                ),
                                thought_signature=sig_bytes,
                            )
                        )
                    else:
                        parts.append(
                            types.Part.from_function_call(
                                name=tc["name"],
                                args=tc.get("arguments") or {},
                            )
                        )
                if parts:
                    contents.append(types.Content(role="model", parts=parts))
            elif role == "tool":
                contents.append(
                    types.Content(
                        role="user",
                        parts=[
                            types.Part.from_function_response(
                                name=msg["name"],
                                response={"result": msg.get("content")},
                            )
                        ],
                    )
                )

        config = types.GenerateContentConfig(
            system_instruction=system_prompt,
            temperature=0.1,
            tools=[types.Tool(function_declarations=func_decls)] if func_decls else None,
        )

        response = await self.client.aio.models.generate_content(
            model=self.model,
            contents=contents,
            config=config,
        )

        text_parts: list[str] = []
        tool_calls: list[ToolCall] = []
        if response.candidates:
            cand = response.candidates[0]
            if cand.content and cand.content.parts:
                for idx, part in enumerate(cand.content.parts):
                    if getattr(part, "text", None):
                        text_parts.append(part.text)
                    fc = getattr(part, "function_call", None)
                    if fc is not None:
                        args = dict(fc.args) if fc.args is not None else {}
                        raw_sig = getattr(part, "thought_signature", None)
                        sig_b64 = (
                            base64.b64encode(raw_sig).decode("ascii")
                            if isinstance(raw_sig, (bytes, bytearray))
                            else raw_sig
                        )
                        tool_calls.append(
                            ToolCall(
                                id=f"call_{idx}_{fc.name}",
                                name=fc.name,
                                arguments=args,
                                thought_signature=sig_b64,
                            )
                        )

        in_tok = 0
        out_tok = 0
        usage = getattr(response, "usage_metadata", None)
        if usage is not None:
            in_tok = int(getattr(usage, "prompt_token_count", 0) or 0)
            out_tok = int(getattr(usage, "candidates_token_count", 0) or 0)

        cost = (in_tok / 1_000_000) * self._INPUT_COST_PER_M + (out_tok / 1_000_000) * self._OUTPUT_COST_PER_M
        return LLMResponse(
            text="".join(text_parts).strip(),
            tool_calls=tool_calls,
            input_tokens=in_tok,
            output_tokens=out_tok,
            estimated_cost_usd=round(cost, 6),
            model=self.model,
        )


class OpenAICompatibleLLMClient:
    """OpenAI-compatible chat completions adapter (works with Groq, OpenRouter, etc.)."""

    def __init__(self, api_key: str, base_url: str, model: str) -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model

    async def generate(
        self,
        *,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> LLMResponse:
        import json

        oai_messages: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]
        for msg in messages:
            role = msg["role"]
            if role == "user":
                oai_messages.append({"role": "user", "content": str(msg.get("content", ""))})
            elif role == "assistant":
                entry: dict[str, Any] = {"role": "assistant", "content": msg.get("content") or ""}
                if msg.get("tool_calls"):
                    entry["tool_calls"] = [
                        {
                            "id": tc["id"],
                            "type": "function",
                            "function": {"name": tc["name"], "arguments": json.dumps(tc.get("arguments") or {})},
                        }
                        for tc in msg["tool_calls"]
                    ]
                oai_messages.append(entry)
            elif role == "tool":
                content = msg.get("content")
                oai_messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": msg.get("tool_call_id", "call_0"),
                        "name": msg["name"],
                        "content": json.dumps(content) if not isinstance(content, str) else content,
                    }
                )

        oai_tools = [
            {
                "type": "function",
                "function": {
                    "name": t["name"],
                    "description": t.get("description", ""),
                    "parameters": t.get("inputSchema") or {"type": "object", "properties": {}},
                },
            }
            for t in tools
        ]

        payload: dict[str, Any] = {
            "model": self.model,
            "messages": oai_messages,
            "temperature": 0.1,
        }
        if oai_tools:
            payload["tools"] = oai_tools
            payload["tool_choice"] = "auto"

        async with httpx.AsyncClient(timeout=45.0) as client:
            resp = await client.post(
                f"{self.base_url}/chat/completions",
                headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
                json=payload,
            )
            resp.raise_for_status()
            data = resp.json()

        msg_obj = data["choices"][0]["message"]
        text = (msg_obj.get("content") or "").strip()
        tool_calls: list[ToolCall] = []
        for tc in msg_obj.get("tool_calls") or []:
            fn = tc.get("function", {})
            raw_args = fn.get("arguments", "{}")
            args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
            tool_calls.append(ToolCall(id=tc.get("id", "call_0"), name=fn.get("name", ""), arguments=args))

        usage = data.get("usage") or {}
        in_tok = int(usage.get("prompt_tokens", 0) or 0)
        out_tok = int(usage.get("completion_tokens", 0) or 0)
        # Conservative estimate for Groq Llama 3.3 70B
        cost = (in_tok / 1_000_000) * 0.59 + (out_tok / 1_000_000) * 0.79
        return LLMResponse(
            text=text,
            tool_calls=tool_calls,
            input_tokens=in_tok,
            output_tokens=out_tok,
            estimated_cost_usd=round(cost, 6),
            model=self.model,
        )


def get_llm_client() -> LLMClient:
    settings = get_settings()
    provider = settings.llm_provider.strip().lower()
    if provider == "gemini":
        if not settings.gemini_api_key or settings.gemini_api_key.startswith("your-"):
            raise RuntimeError("GEMINI_API_KEY is not configured in .env.")
        return GeminiLLMClient(api_key=settings.gemini_api_key, model=settings.gemini_model)
    if provider == "openai_compatible":
        if not settings.openai_api_key:
            raise RuntimeError("OPENAI_API_KEY is not configured in .env.")
        return OpenAICompatibleLLMClient(
            api_key=settings.openai_api_key,
            base_url=settings.openai_base_url,
            model=settings.openai_model,
        )
    raise RuntimeError(f"LLM_PROVIDER '{provider}' is disabled or unsupported.")
