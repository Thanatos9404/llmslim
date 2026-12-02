"""LLMSlim: local-first context planning and prompt compression.

Quickstart:
    >>> from llmslim import compress
    >>> result = compress(my_long_prompt, target_ratio=0.5, detect_content=True)
    >>> print(result.compressed_text)
    >>> print(result.detailed_summary())
"""

import importlib
from typing import TYPE_CHECKING, Any

from .adapters import (
    generic_request,
    make_openai_agents_input_filter,
    openai_compatible_request,
    sarvam_messages,
)
from .analysis import ContentProfile, ContentType, analyze
from .cache import (
    PROVIDER_CAPABILITIES,
    CacheCapabilities,
    CacheManager,
    CachePlan,
    CachePolicy,
    CacheSegment,
    CacheStatus,
    CacheTelemetry,
    cache_cost_breakdown,
    compile_cache_plan,
    estimate_cache_cost,
)
from .cache_adapters import (
    anthropic_messages_request,
    gemini_cached_content_request,
    gemini_generate_request,
    openai_responses_request,
    parse_cache_telemetry,
    request_bytes,
    vllm_chat_request,
)
from .context import (
    ContextSource,
    ContextSourceError,
    ContextStore,
    InMemoryContextSource,
    InMemoryContextStore,
    collect_context_sources,
)
from .context_graph import ContextEdge, ContextGraph, EdgeType
from .context_policy import ContextPolicy
from .core import CompressionResult, ContextCompressor, ContextRole, compress
from .cost import MODEL_PRICING, CostEstimate, estimate_cost_savings, list_supported_models
from .envelope import ContextEnvelope
from .modes import get_mode, list_modes
from .pipelines import compress_chat_messages, compress_documents
from .planning import (
    AdaptiveContextPlanner,
    CandidateMethod,
    ContextBudget,
    ContextItem,
    ContextKind,
    ContextPlan,
    InfeasibleContextError,
    MCPAdaptiveContextPlan,
    ModelProfile,
    PlannerPolicy,
    PolicyPreset,
    plan_context,
    plan_mcp_context,
)
from .planning.candidates import render_context_item, rendered_token_count
from .planning.progressive import plan_context_v2
from .quality import QualityReport
from .rewrite import (
    BaseRewriteProvider,
    CallableProvider,
    RewriteEngine,
    RewriteMetadata,
    RewriteRequest,
    RewriteValidator,
    ValidationResult,
)
from .runtime import ContextRuntime, ContextTrace, ModelInput, PreparedContext, RuntimeSession
from .self_hosted import TransformersKVSession
from .tokens import (
    TokenCounter,
    count_tokens,
    count_tokens_batch,
    token_counter_for,
    use_token_counter,
)

if TYPE_CHECKING:
    from ._fit import fit_text
    from ._json_output import is_json, shorten_json
    from ._tool_output import TOOL_HINT, shorten_tool_output
    from ._warmup import warmup

# The tool-output functions are imported when they are first used, so that ``import llmslim`` takes no
# longer than it did before they were public. ``from llmslim import fit_text`` works as for any other name.
_ON_FIRST_USE = {
    "fit_text": "_fit",
    "is_json": "_json_output",
    "shorten_json": "_json_output",
    "TOOL_HINT": "_tool_output",
    "shorten_tool_output": "_tool_output",
    "warmup": "_warmup",
}


def __getattr__(name: str) -> Any:
    module = _ON_FIRST_USE.get(name)
    if module is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(importlib.import_module(f"{__name__}.{module}"), name)
    globals()[name] = value
    return value


__version__ = "1.0.0rc1"

__all__ = [
    "compress",
    "ContextCompressor",
    "ContextRole",
    "CompressionResult",
    "ContentType",
    "ContentProfile",
    "analyze",
    "list_modes",
    "get_mode",
    "compress_chat_messages",
    "compress_documents",
    "fit_text",
    "shorten_tool_output",
    "TOOL_HINT",
    "shorten_json",
    "is_json",
    "warmup",
    "estimate_cost_savings",
    "list_supported_models",
    "CostEstimate",
    "MODEL_PRICING",
    "count_tokens",
    "count_tokens_batch",
    "token_counter_for",
    "use_token_counter",
    "TokenCounter",
    "BaseRewriteProvider",
    "CallableProvider",
    "RewriteRequest",
    "RewriteEngine",
    "RewriteMetadata",
    "RewriteValidator",
    "ValidationResult",
    "ContextSource",
    "ContextSourceError",
    "ContextStore",
    "InMemoryContextSource",
    "InMemoryContextStore",
    "collect_context_sources",
    "plan_context",
    "AdaptiveContextPlanner",
    "ContextItem",
    "ContextKind",
    "ContextBudget",
    "ContextPlan",
    "CandidateMethod",
    "PlannerPolicy",
    "PolicyPreset",
    "ModelProfile",
    "InfeasibleContextError",
    "MCPAdaptiveContextPlan",
    "plan_mcp_context",
    "ContextEnvelope",
    "ContextGraph",
    "ContextEdge",
    "EdgeType",
    "ContextPolicy",
    "QualityReport",
    "ContextRuntime",
    "RuntimeSession",
    "PreparedContext",
    "ModelInput",
    "ContextTrace",
    "plan_context_v2",
    "render_context_item",
    "rendered_token_count",
    "generic_request",
    "sarvam_messages",
    "openai_compatible_request",
    "make_openai_agents_input_filter",
    "CacheCapabilities",
    "CacheManager",
    "CachePlan",
    "CachePolicy",
    "CacheSegment",
    "CacheStatus",
    "CacheTelemetry",
    "PROVIDER_CAPABILITIES",
    "estimate_cache_cost",
    "cache_cost_breakdown",
    "compile_cache_plan",
    "openai_responses_request",
    "anthropic_messages_request",
    "gemini_generate_request",
    "gemini_cached_content_request",
    "parse_cache_telemetry",
    "request_bytes",
    "vllm_chat_request",
    "TransformersKVSession",
    "__version__",
]
