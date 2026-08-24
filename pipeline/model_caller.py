# pipeline/model_caller.py
# Single point of entry for all LLM API calls in the pipeline.
#
# Stub mode (stub_mode: true in config/models.yaml):
#   Returns a labeled placeholder without making any API call.
#   Safe to run without API keys.
#
# Live mode (stub_mode: false):
#   Calls the assigned model via LiteLLM.
#   Logs tokens and estimated cost to logs/token_costs.csv.
#   Raises ModelCallError on failure.
#
# Usage:
#   from pipeline.model_caller import call_model
#   response = call_model(
#       node_name="jd_parser",
#       messages=[{"role": "user", "content": "..."}],
#       application_id=packet.application_id,
#   )
#   if not response.is_stub:
#       parsed = json.loads(response.content)

import csv
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from pipeline.config_loader import get_models_config

COST_LOG_PATH = Path(__file__).parent.parent / "logs" / "token_costs.csv"
_COST_LOG_HEADERS = [
    "timestamp", "application_id", "node", "model",
    "input_tokens", "output_tokens", "estimated_cost",
    "status", "error_type", "error", "prompt_path",
]


def _classify_error(e: Exception) -> str:
    """Classify a litellm / requests exception into a stable error_type string."""
    cls_name = type(e).__name__.lower()
    msg = str(e).lower()

    # Try litellm-specific exception classes first (only available if litellm is imported)
    try:
        import litellm.exceptions as _le
        if isinstance(e, _le.AuthenticationError):
            return "auth_error"
        if isinstance(e, _le.RateLimitError):
            return "rate_limit"
        if hasattr(_le, "BudgetExceededError") and isinstance(e, _le.BudgetExceededError):
            return "budget_exceeded"
        if hasattr(_le, "Timeout") and isinstance(e, _le.Timeout):
            return "timeout"
        if hasattr(_le, "APIConnectionError") and isinstance(e, _le.APIConnectionError):
            return "connection_error"
        if isinstance(e, _le.APIError):
            return "provider_error"
        if isinstance(e, _le.BadRequestError):
            return "invalid_request"
    except Exception:
        pass

    # Fallback: classify by class name and message keywords
    if "auth" in cls_name or "authentication" in msg or "api key" in msg or "401" in msg:
        return "auth_error"
    if "ratelimit" in cls_name or "rate_limit" in msg or "429" in msg:
        return "rate_limit"
    if "budget" in cls_name or "quota" in msg or "quota" in cls_name or "billing" in msg:
        return "budget_exceeded"
    if "timeout" in cls_name or "timeout" in msg or "timed out" in msg:
        return "timeout"
    if "connection" in cls_name or "connection" in msg or "network" in msg:
        return "connection_error"
    if "json" in cls_name or "decode" in cls_name or "invalid json" in msg:
        return "invalid_response"
    if "apierror" in cls_name or "500" in msg or "503" in msg:
        return "provider_error"
    return "unknown_error"

# Maps models.yaml cost_reference keys to model strings.
# cost_reference keys use underscores; model strings use slashes and hyphens.
_COST_KEY_MAP = {
    "anthropic/claude-sonnet-4-6": "anthropic_claude_sonnet_4_6",
    "openai/gpt-4o-mini": "openai_gpt_4o_mini",
    "openai/gpt-4o": "openai_gpt_4o",
    "gemini/gemini-2.5-flash": "google_gemini_2_5_flash",
    "gemini/gemini-2.5-flash-lite": "google_gemini_2_5_flash_lite",
}


@dataclass
class ModelResponse:
    content: str
    model: str
    input_tokens: int
    output_tokens: int
    estimated_cost: float
    is_stub: bool = False
    grounding_sources: Optional[list] = None  # [{"title": str, "url": str}, ...] when web_search_options was used


class ModelCallError(Exception):
    """Raised when a live model call fails. Carries error_type for dashboard display."""
    def __init__(self, message: str, error_type: str = "unknown_error"):
        super().__init__(message)
        self.error_type = error_type


def _estimate_cost(
    model_str: str,
    input_tokens: int,
    output_tokens: int,
    cost_reference: dict,
) -> float:
    key = _COST_KEY_MAP.get(model_str, "")
    rates = cost_reference.get(key, {})
    if not rates:
        return 0.0
    input_cost = rates.get("input_per_mtok", 0.0) * input_tokens / 1_000_000
    output_cost = rates.get("output_per_mtok", 0.0) * output_tokens / 1_000_000
    return round(input_cost + output_cost, 6)


def _log_call(
    application_id: str,
    node: str,
    model: str,
    input_tokens: int,
    output_tokens: int,
    estimated_cost: float,
    status: str,
    error_type: str = "",
    error: str = "",
    prompt_path: str = "",
) -> None:
    COST_LOG_PATH.parent.mkdir(exist_ok=True)
    write_header = not COST_LOG_PATH.exists()
    with open(COST_LOG_PATH, "a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=_COST_LOG_HEADERS)
        if write_header:
            writer.writeheader()
        writer.writerow({
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "application_id": application_id,
            "node": node,
            "model": model,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "estimated_cost": estimated_cost,
            "status": status,
            "error_type": error_type,
            "error": error,
            "prompt_path": prompt_path,
        })


def call_model(
    node_name: str,
    messages: list[dict],
    application_id: str = "unknown",
    temperature_override: Optional[float] = None,
    max_tokens_override: Optional[int] = None,
    prompt_path: str = "",
    web_search_options: Optional[dict] = None,
    response_format: Optional[dict] = None,
) -> ModelResponse:
    """
    Call the configured model for a pipeline node.

    In stub mode: returns a labeled placeholder without making an API call.
    In live mode: calls via LiteLLM, logs tokens and cost to logs/token_costs.csv.

    Args:
        node_name:            Pipeline node name. Must match a key under
                              nodes: in config/models.yaml.
        messages:             List of {role, content} message dicts.
        application_id:       Used for cost log attribution.
        temperature_override: Overrides the models.yaml temperature for this call.
        max_tokens_override:  Overrides the models.yaml max_tokens for this call.
        web_search_options:   Passed through to litellm.completion() to enable
                              live grounded search (e.g. {"search_context_size":
                              "low"} for Gemini). Verified working via Gemini's
                              googleSearch grounding — returns real citations in
                              response, not training-data-only guessing. Only
                              pass this for nodes that genuinely need live
                              retrieval (company research), not by default.
        response_format:      Passed through to litellm.completion() for real,
                              provider-enforced structured output (json_schema
                              mode) — e.g. {"type": "json_schema", "json_schema":
                              {"name": ..., "schema": {...}}}. Verified live
                              against anthropic/claude-sonnet-4-6: litellm routes
                              this through Anthropic's native structured-output
                              API for this model, returning clean JSON with no
                              markdown fences to strip (internal design notes (not in this public copy)
                              §5.1) — unlike the bare try/except json.loads()
                              pattern used elsewhere in this codebase (jd_parser.py),
                              only pass this when the shape genuinely needs
                              enforcing, not by default.

    Returns:
        ModelResponse with content, token counts, estimated cost, is_stub flag,
        and grounding_sources (populated only when web_search_options was used
        and the provider returned grounding metadata).

    Raises:
        ModelCallError: If the node is not configured, or the API call fails.
    """
    models_config = get_models_config()
    stub_mode = models_config.get("stub_mode", True)

    node_cfg = models_config.get("nodes", {}).get(node_name)
    if not node_cfg:
        raise ModelCallError(f"No model config found for node '{node_name}' in config/models.yaml")

    model_str = node_cfg["model"]
    temperature = temperature_override if temperature_override is not None else node_cfg.get("temperature", 0.2)
    max_tokens = max_tokens_override if max_tokens_override is not None else node_cfg.get("max_tokens", 1000)

    if stub_mode:
        return ModelResponse(
            content=(
                f"[STUB] node={node_name} model={model_str} — "
                "stub_mode is true. Set stub_mode: false in config/models.yaml "
                "and add API keys to .env to activate live calls."
            ),
            model=model_str,
            input_tokens=0,
            output_tokens=0,
            estimated_cost=0.0,
            is_stub=True,
        )

    # Live mode — requires litellm and provider API keys in environment
    try:
        import litellm
        completion_kwargs = dict(
            model=model_str,
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
        )
        if web_search_options:
            completion_kwargs["web_search_options"] = web_search_options
        if response_format:
            completion_kwargs["response_format"] = response_format

        response = litellm.completion(**completion_kwargs)
        content = response.choices[0].message.content or ""
        input_tokens = response.usage.prompt_tokens if response.usage else 0
        output_tokens = response.usage.completion_tokens if response.usage else 0
        cost_reference = models_config.get("cost_reference", {})
        estimated_cost = _estimate_cost(model_str, input_tokens, output_tokens, cost_reference)

        grounding_sources = None
        if web_search_options:
            grounding_metadata = getattr(response, "vertex_ai_grounding_metadata", None)
            if grounding_metadata:
                chunks = []
                for entry in grounding_metadata:
                    for chunk in entry.get("groundingChunks", []):
                        web = chunk.get("web", {})
                        if web.get("uri"):
                            chunks.append({"title": web.get("title", ""), "url": web["uri"]})
                grounding_sources = chunks or None

        _log_call(
            application_id=application_id,
            node=node_name,
            model=model_str,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            estimated_cost=estimated_cost,
            status="success",
            prompt_path=prompt_path,
        )

        return ModelResponse(
            content=content,
            model=model_str,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            estimated_cost=estimated_cost,
            is_stub=False,
            grounding_sources=grounding_sources,
        )

    except Exception as e:
        error_type = _classify_error(e)
        _log_call(
            application_id=application_id,
            node=node_name,
            model=model_str,
            input_tokens=0,
            output_tokens=0,
            estimated_cost=0.0,
            status="error",
            error_type=error_type,
            error=str(e),
            prompt_path=prompt_path,
        )
        raise ModelCallError(
            f"Model call failed — node={node_name}, model={model_str} "
            f"[{error_type}]: {e}",
            error_type=error_type,
        ) from e
