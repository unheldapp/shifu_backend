"""
Multi-model AI Provider Abstraction for the Category Intelligence Engine.

Provides a pluggable interface for executing category-level prompts against
multiple AI providers (OpenAI, Gemini, Anthropic, Perplexity).  Each provider
is lazily initialised, handles its own errors, and exposes a uniform
``ProviderResponse`` contract.

Architecture:
    - ``AIProvider`` (ABC) defines the contract every provider implements.
    - Four concrete providers wrap their respective SDKs.
    - ``ProviderRegistry`` reads ``settings.AI_PROVIDER_CONFIG`` to decide
      which providers and models are enabled.
    - All third-party library imports are **lazy** -- if a package is not
      installed the provider simply reports ``is_configured = False``.
    - Clients are created once (lazy) and reused across threads (same pattern
      as the existing ``CategoryScanService``).
"""

from __future__ import annotations

import logging
import os
import threading
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Dict, List, Optional

from django.conf import settings

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Response dataclass (unified across all providers)
# ---------------------------------------------------------------------------

@dataclass
class ProviderResponse:
    """
    Unified response container returned by every AI provider.

    Fields:
        text:               The AI-generated text.
        tokens_used:        Total tokens consumed (prompt + completion).
        prompt_tokens:      Input / prompt tokens.
        completion_tokens:  Output / completion tokens.
        model:              Actual model string used (may differ from request
                            if the provider remaps model names).
        provider:           Provider name (e.g. 'openai', 'gemini').
        citations:          List of citation URLs (Perplexity-specific).
        metadata:           Arbitrary provider-specific metadata.
    """
    text: str
    tokens_used: int
    prompt_tokens: int
    completion_tokens: int
    model: str
    provider: str
    citations: List[str] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Abstract base class
# ---------------------------------------------------------------------------

class AIProvider(ABC):
    """
    Abstract base class for AI providers.

    Subclasses must implement:
        - ``execute_prompt``     -- run a single prompt
        - ``get_available_models`` -- return the list of supported models
        - ``calculate_cost``     -- estimate cost from token counts
        - ``is_configured``      -- check API key + library availability
    """

    name: str = ''           # e.g. 'openai', 'gemini', 'anthropic', 'perplexity'
    display_name: str = ''   # e.g. 'OpenAI', 'Google Gemini'

    @abstractmethod
    def execute_prompt(
        self,
        prompt_text: str,
        system_prompt: str,
        model: str,
        temperature: float = 0.4,
        max_tokens: int = 1000,
    ) -> ProviderResponse:
        """Execute a prompt and return a ``ProviderResponse``."""

    @abstractmethod
    def get_available_models(self) -> List[dict]:
        """
        Return available models for this provider.

        Each entry is a dict with at least ``{'model': str, 'display_name': str}``.
        """

    @abstractmethod
    def calculate_cost(
        self,
        model: str,
        prompt_tokens: int,
        completion_tokens: int,
    ) -> Decimal:
        """Estimate cost in USD given token counts."""

    @property
    @abstractmethod
    def is_configured(self) -> bool:
        """Return True if the API key is set AND the SDK library is importable."""


# ---------------------------------------------------------------------------
# OpenAI Provider
# ---------------------------------------------------------------------------

class OpenAIProvider(AIProvider):
    """
    OpenAI provider using the ``openai`` Python SDK.

    Supports both the Responses API (with ``web_search`` tool for capable
    models) and the Chat Completions API.  Falls back to Chat Completions
    if the Responses API call fails.

    Models:
        - gpt-4o-mini  (Tier A -- cheap, fast)
        - gpt-4o       (Tier B -- capable, web search)
        - gpt-5-mini   (Tier A -- cheap, fast)
        - gpt-5        (Tier B -- capable, web search)
    """

    name = 'openai'
    display_name = 'OpenAI'

    # Per-1M-token pricing
    MODEL_PRICING: Dict[str, Dict[str, Decimal]] = {
        'gpt-4o-mini': {
            'prompt_cost_per_1m': Decimal('0.15'),
            'completion_cost_per_1m': Decimal('0.60'),
        },
        'gpt-5-mini': {
            'prompt_cost_per_1m': Decimal('0.15'),
            'completion_cost_per_1m': Decimal('0.60'),
        },
        'gpt-4o': {
            'prompt_cost_per_1m': Decimal('2.50'),
            'completion_cost_per_1m': Decimal('10.00'),
        },
        'gpt-5': {
            'prompt_cost_per_1m': Decimal('2.50'),
            'completion_cost_per_1m': Decimal('10.00'),
        },
    }

    # Models that support the Responses API with web_search
    # All OpenAI models use web search for fresh, current brand data
    WEB_SEARCH_MODELS = {'gpt-4o', 'gpt-4o-mini', 'gpt-4.1', 'gpt-4.1-mini', 'gpt-4.1-nano', 'gpt-5', 'gpt-5-mini'}

    def __init__(self) -> None:
        self._client = None
        self._lock = threading.Lock()

    # -- Lazy client --------------------------------------------------------

    @property
    def _openai_client(self):
        """Lazy-initialise the OpenAI client (thread-safe, reused)."""
        if self._client is None:
            with self._lock:
                if self._client is None:  # double-checked locking
                    from openai import OpenAI  # always available (in requirements.txt)

                    base_url = getattr(settings, 'OPENAI_BASE_URL', '')
                    self._client = OpenAI(
                        api_key=settings.OPENAI_API_KEY,
                        base_url=(
                            base_url
                            if base_url and base_url != 'https://api.openai.com/v1'
                            else None
                        ),
                    )
        return self._client

    # -- Contract -----------------------------------------------------------

    @property
    def is_configured(self) -> bool:
        api_key = getattr(settings, 'OPENAI_API_KEY', '') or ''
        if not api_key or api_key == 'dummy-key-replace-me':
            return False
        try:
            import openai  # noqa: F401
            return True
        except ImportError:
            return False

    def get_available_models(self) -> List[dict]:
        return [
            {'model': 'gpt-4o-mini', 'display_name': 'GPT-4o Mini', 'tier': 'A'},
            {'model': 'gpt-4o', 'display_name': 'GPT-4o', 'tier': 'B'},
            {'model': 'gpt-5-mini', 'display_name': 'GPT-5 Mini', 'tier': 'A'},
            {'model': 'gpt-5', 'display_name': 'GPT-5', 'tier': 'B'},
        ]

    def execute_prompt(
        self,
        prompt_text: str,
        system_prompt: str,
        model: str,
        temperature: float = 0.4,
        max_tokens: int = 1000,
    ) -> ProviderResponse:
        """
        Execute via Responses API (web_search) for capable models,
        falling back to Chat Completions.
        """
        client = self._openai_client
        use_web_search = model in self.WEB_SEARCH_MODELS

        response_text = ''
        prompt_tokens = 0
        completion_tokens = 0
        tokens_used = 0

        citations = []
        if use_web_search:
            try:
                response_text, tokens_used, prompt_tokens, completion_tokens, citations = (
                    self._call_responses_api(client, model, prompt_text, system_prompt, temperature, max_tokens)
                )
            except Exception as exc:
                logger.warning(
                    "OpenAI Responses API (web_search) failed for model=%s, "
                    "falling back to Chat Completions: %s",
                    model, exc,
                )
                use_web_search = False

        if not use_web_search or not response_text:
            response_text, tokens_used, prompt_tokens, completion_tokens = (
                self._call_chat_completions(client, model, prompt_text, system_prompt, temperature, max_tokens)
            )

        if not response_text:
            raise ValueError("OpenAI returned an empty response")

        return ProviderResponse(
            text=response_text,
            tokens_used=tokens_used,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            model=model,
            provider=self.name,
            citations=[c['url'] for c in citations] if citations else [],
            metadata={'citation_details': citations} if citations else {},
        )

    def calculate_cost(
        self,
        model: str,
        prompt_tokens: int,
        completion_tokens: int,
    ) -> Decimal:
        pricing = self.MODEL_PRICING.get(model)
        if pricing is None:
            logger.warning("Unknown OpenAI model '%s' -- using gpt-4o-mini pricing.", model)
            pricing = self.MODEL_PRICING['gpt-4o-mini']

        prompt_cost = Decimal(prompt_tokens) / Decimal('1000000') * pricing['prompt_cost_per_1m']
        completion_cost = Decimal(completion_tokens) / Decimal('1000000') * pricing['completion_cost_per_1m']
        return prompt_cost + completion_cost

    # -- Internal helpers ---------------------------------------------------

    @staticmethod
    def _call_responses_api(client, model, prompt_text, system_prompt, temperature, max_tokens):
        """Call OpenAI Responses API with web_search tool."""
        response = client.responses.create(
            model=model,
            tools=[{"type": "web_search"}],
            instructions=system_prompt,
            input=prompt_text,
            max_output_tokens=max_tokens,
            temperature=temperature,
        )

        response_text = response.output_text
        tokens_used = 0
        prompt_tokens = 0
        completion_tokens = 0
        citations = []

        if hasattr(response, 'usage') and response.usage:
            tokens_used = getattr(response.usage, 'total_tokens', 0)
            prompt_tokens = (
                getattr(response.usage, 'prompt_tokens', 0)
                or getattr(response.usage, 'input_tokens', 0)
                or 0
            )
            completion_tokens = (
                getattr(response.usage, 'completion_tokens', 0)
                or getattr(response.usage, 'output_tokens', 0)
                or 0
            )
        else:
            tokens_used = len(prompt_text.split()) + len(response_text.split())
            prompt_tokens = len(prompt_text.split())
            completion_tokens = len(response_text.split())

        # Extract citation URLs from response annotations
        for item in response.output:
            if hasattr(item, 'content'):
                for content_block in item.content:
                    if hasattr(content_block, 'annotations') and content_block.annotations:
                        for ann in content_block.annotations:
                            if hasattr(ann, 'url') and ann.url:
                                citations.append({
                                    'url': ann.url,
                                    'title': getattr(ann, 'title', '') or '',
                                })

        return response_text, tokens_used, prompt_tokens, completion_tokens, citations

    @staticmethod
    def _call_chat_completions(client, model, prompt_text, system_prompt, temperature, max_tokens):
        """Call OpenAI Chat Completions API (no web search)."""
        # Avoid reasoning models that waste tokens on chain-of-thought
        effective_model = model if 'gpt-5-mini' not in model.lower() else 'gpt-4o-mini'

        response = client.chat.completions.create(
            model=effective_model,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": prompt_text},
            ],
            max_completion_tokens=max_tokens,
            temperature=temperature,
        )

        response_text = response.choices[0].message.content or ''
        tokens_used = response.usage.total_tokens
        prompt_tokens = response.usage.prompt_tokens
        completion_tokens = response.usage.completion_tokens

        return response_text, tokens_used, prompt_tokens, completion_tokens


# ---------------------------------------------------------------------------
# Gemini Provider
# ---------------------------------------------------------------------------

class GeminiProvider(AIProvider):
    """
    Google Gemini provider using the ``google-generativeai`` library.

    The SDK is imported lazily -- if the package is not installed, the
    provider reports ``is_configured = False`` and is silently skipped.

    Models:
        - gemini-2.0-flash  (Tier A -- fast, cheap)
        - gemini-2.0-pro    (Tier B -- capable)
    """

    name = 'gemini'
    display_name = 'Google Gemini'

    MODEL_PRICING: Dict[str, Dict[str, Decimal]] = {
        'gemini-2.0-flash': {
            'prompt_cost_per_1m': Decimal('0.10'),
            'completion_cost_per_1m': Decimal('0.40'),
        },
        'gemini-2.0-pro': {
            'prompt_cost_per_1m': Decimal('1.25'),
            'completion_cost_per_1m': Decimal('5.00'),
        },
    }

    def __init__(self) -> None:
        self._client = None
        self._lock = threading.Lock()
        self._library_available: Optional[bool] = None

    # -- Lazy client --------------------------------------------------------

    def _get_api_key(self) -> str:
        return (
            getattr(settings, 'GEMINI_API_KEY', '')
            or os.environ.get('GEMINI_API_KEY', '')
        )

    def _check_library(self) -> bool:
        """Check if google-generativeai is importable (cached)."""
        if self._library_available is None:
            try:
                import google.generativeai  # noqa: F401
                self._library_available = True
            except ImportError:
                logger.info("google-generativeai not installed -- Gemini provider unavailable.")
                self._library_available = False
        return self._library_available

    def _get_client(self, model_name: str):
        """
        Return a ``google.generativeai.GenerativeModel`` for *model_name*.

        The API key is configured once; models are lightweight wrappers.
        """
        import google.generativeai as genai

        if self._client is None:
            with self._lock:
                if self._client is None:
                    genai.configure(api_key=self._get_api_key())
                    self._client = genai  # mark as configured
        return genai.GenerativeModel(model_name)

    # -- Contract -----------------------------------------------------------

    @property
    def is_configured(self) -> bool:
        if not self._check_library():
            return False
        api_key = self._get_api_key()
        return bool(api_key)

    def get_available_models(self) -> List[dict]:
        return [
            {'model': 'gemini-2.0-flash', 'display_name': 'Gemini 2.0 Flash', 'tier': 'A'},
            {'model': 'gemini-2.0-pro', 'display_name': 'Gemini 2.0 Pro', 'tier': 'B'},
        ]

    def execute_prompt(
        self,
        prompt_text: str,
        system_prompt: str,
        model: str,
        temperature: float = 0.4,
        max_tokens: int = 1000,
    ) -> ProviderResponse:
        import google.generativeai as genai

        generative_model = self._get_client(model)

        generation_config = genai.types.GenerationConfig(
            temperature=temperature,
            max_output_tokens=max_tokens,
        )

        # Gemini uses system_instruction on the model; combine system + user
        # prompt as a single contents string for simplicity.
        full_prompt = f"{system_prompt}\n\n{prompt_text}" if system_prompt else prompt_text

        try:
            response = generative_model.generate_content(
                full_prompt,
                generation_config=generation_config,
            )
        except Exception as exc:
            raise RuntimeError(f"Gemini API error for model={model}: {exc}") from exc

        response_text = ''
        if response.candidates:
            parts = response.candidates[0].content.parts
            response_text = ''.join(part.text for part in parts if hasattr(part, 'text'))

        if not response_text:
            raise ValueError(f"Gemini returned an empty response for model={model}")

        # Token usage
        prompt_tokens = 0
        completion_tokens = 0
        tokens_used = 0

        if hasattr(response, 'usage_metadata') and response.usage_metadata:
            prompt_tokens = getattr(response.usage_metadata, 'prompt_token_count', 0) or 0
            completion_tokens = getattr(response.usage_metadata, 'candidates_token_count', 0) or 0
            tokens_used = prompt_tokens + completion_tokens
        else:
            # Rough estimate
            prompt_tokens = len(full_prompt.split())
            completion_tokens = len(response_text.split())
            tokens_used = prompt_tokens + completion_tokens

        return ProviderResponse(
            text=response_text,
            tokens_used=tokens_used,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            model=model,
            provider=self.name,
        )

    def calculate_cost(
        self,
        model: str,
        prompt_tokens: int,
        completion_tokens: int,
    ) -> Decimal:
        pricing = self.MODEL_PRICING.get(model)
        if pricing is None:
            logger.warning("Unknown Gemini model '%s' -- using gemini-2.0-flash pricing.", model)
            pricing = self.MODEL_PRICING['gemini-2.0-flash']

        prompt_cost = Decimal(prompt_tokens) / Decimal('1000000') * pricing['prompt_cost_per_1m']
        completion_cost = Decimal(completion_tokens) / Decimal('1000000') * pricing['completion_cost_per_1m']
        return prompt_cost + completion_cost


# ---------------------------------------------------------------------------
# Anthropic Provider
# ---------------------------------------------------------------------------

class AnthropicProvider(AIProvider):
    """
    Anthropic provider using the ``anthropic`` Python SDK.

    The SDK is imported lazily -- if the package is not installed, the
    provider reports ``is_configured = False`` and is silently skipped.

    Models:
        - claude-sonnet-4-5  (Tier B)
        - claude-haiku-4-5   (Tier A)
    """

    name = 'anthropic'
    display_name = 'Anthropic'

    MODEL_PRICING: Dict[str, Dict[str, Decimal]] = {
        'claude-sonnet-4-5': {
            'prompt_cost_per_1m': Decimal('3.00'),
            'completion_cost_per_1m': Decimal('15.00'),
        },
        'claude-haiku-4-5': {
            'prompt_cost_per_1m': Decimal('0.80'),
            'completion_cost_per_1m': Decimal('4.00'),
        },
    }

    def __init__(self) -> None:
        self._client = None
        self._lock = threading.Lock()
        self._library_available: Optional[bool] = None

    # -- Lazy client --------------------------------------------------------

    def _get_api_key(self) -> str:
        return (
            getattr(settings, 'ANTHROPIC_API_KEY', '')
            or os.environ.get('ANTHROPIC_API_KEY', '')
        )

    def _check_library(self) -> bool:
        if self._library_available is None:
            try:
                import anthropic  # noqa: F401
                self._library_available = True
            except ImportError:
                logger.info("anthropic not installed -- Anthropic provider unavailable.")
                self._library_available = False
        return self._library_available

    def _get_client(self):
        if self._client is None:
            with self._lock:
                if self._client is None:
                    import anthropic
                    self._client = anthropic.Anthropic(api_key=self._get_api_key())
        return self._client

    # -- Contract -----------------------------------------------------------

    @property
    def is_configured(self) -> bool:
        if not self._check_library():
            return False
        api_key = self._get_api_key()
        return bool(api_key)

    def get_available_models(self) -> List[dict]:
        return [
            {'model': 'claude-sonnet-4-5', 'display_name': 'Claude Sonnet 4.5', 'tier': 'B'},
            {'model': 'claude-haiku-4-5', 'display_name': 'Claude Haiku 4.5', 'tier': 'A'},
        ]

    def execute_prompt(
        self,
        prompt_text: str,
        system_prompt: str,
        model: str,
        temperature: float = 0.4,
        max_tokens: int = 1000,
    ) -> ProviderResponse:
        client = self._get_client()

        try:
            message = client.messages.create(
                model=model,
                max_tokens=max_tokens,
                temperature=temperature,
                system=system_prompt,
                messages=[
                    {"role": "user", "content": prompt_text},
                ],
            )
        except Exception as exc:
            raise RuntimeError(f"Anthropic API error for model={model}: {exc}") from exc

        # Extract text from content blocks
        response_text = ''
        if message.content:
            response_text = ''.join(
                block.text for block in message.content
                if hasattr(block, 'text')
            )

        if not response_text:
            raise ValueError(f"Anthropic returned an empty response for model={model}")

        prompt_tokens = getattr(message.usage, 'input_tokens', 0) or 0
        completion_tokens = getattr(message.usage, 'output_tokens', 0) or 0
        tokens_used = prompt_tokens + completion_tokens

        return ProviderResponse(
            text=response_text,
            tokens_used=tokens_used,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            model=model,
            provider=self.name,
        )

    def calculate_cost(
        self,
        model: str,
        prompt_tokens: int,
        completion_tokens: int,
    ) -> Decimal:
        pricing = self.MODEL_PRICING.get(model)
        if pricing is None:
            logger.warning("Unknown Anthropic model '%s' -- using claude-haiku-4-5 pricing.", model)
            pricing = self.MODEL_PRICING['claude-haiku-4-5']

        prompt_cost = Decimal(prompt_tokens) / Decimal('1000000') * pricing['prompt_cost_per_1m']
        completion_cost = Decimal(completion_tokens) / Decimal('1000000') * pricing['completion_cost_per_1m']
        return prompt_cost + completion_cost


# ---------------------------------------------------------------------------
# Perplexity Provider
# ---------------------------------------------------------------------------

class PerplexityProvider(AIProvider):
    """
    Perplexity provider using the OpenAI-compatible API at
    ``https://api.pplx.ai``.

    Perplexity responses may include citations -- these are extracted
    from the response and stored in ``ProviderResponse.citations``.

    Models:
        - sonar       (Tier A -- fast, grounded search)
        - sonar-pro   (Tier B -- deeper reasoning)
    """

    name = 'perplexity'
    display_name = 'Perplexity'

    MODEL_PRICING: Dict[str, Dict[str, Decimal]] = {
        'sonar': {
            'prompt_cost_per_1m': Decimal('1.00'),
            'completion_cost_per_1m': Decimal('1.00'),
        },
        'sonar-pro': {
            'prompt_cost_per_1m': Decimal('3.00'),
            'completion_cost_per_1m': Decimal('15.00'),
        },
    }

    PERPLEXITY_BASE_URL = 'https://api.pplx.ai'

    def __init__(self) -> None:
        self._client = None
        self._lock = threading.Lock()

    # -- Lazy client --------------------------------------------------------

    def _get_api_key(self) -> str:
        return (
            getattr(settings, 'PERPLEXITY_API_KEY', '')
            or os.environ.get('PERPLEXITY_API_KEY', '')
        )

    def _get_client(self):
        """
        Return an ``openai.OpenAI`` client pointed at the Perplexity API.

        Reuses the openai library (which is a project dependency) with a
        custom ``base_url``.
        """
        if self._client is None:
            with self._lock:
                if self._client is None:
                    from openai import OpenAI
                    self._client = OpenAI(
                        api_key=self._get_api_key(),
                        base_url=self.PERPLEXITY_BASE_URL,
                    )
        return self._client

    # -- Contract -----------------------------------------------------------

    @property
    def is_configured(self) -> bool:
        api_key = self._get_api_key()
        if not api_key:
            return False
        # Perplexity uses the openai library, which is always available
        try:
            import openai  # noqa: F401
            return True
        except ImportError:
            return False

    def get_available_models(self) -> List[dict]:
        return [
            {'model': 'sonar', 'display_name': 'Perplexity Sonar', 'tier': 'A'},
            {'model': 'sonar-pro', 'display_name': 'Perplexity Sonar Pro', 'tier': 'B'},
        ]

    def execute_prompt(
        self,
        prompt_text: str,
        system_prompt: str,
        model: str,
        temperature: float = 0.4,
        max_tokens: int = 1000,
    ) -> ProviderResponse:
        client = self._get_client()

        try:
            response = client.chat.completions.create(
                model=model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": prompt_text},
                ],
                max_tokens=max_tokens,
                temperature=temperature,
            )
        except Exception as exc:
            raise RuntimeError(f"Perplexity API error for model={model}: {exc}") from exc

        response_text = response.choices[0].message.content or '' if response.choices else ''

        if not response_text:
            raise ValueError(f"Perplexity returned an empty response for model={model}")

        # Extract citations if present (Perplexity-specific)
        citations: List[str] = []
        if hasattr(response, 'citations') and response.citations:
            citations = list(response.citations)
        # Some Perplexity API versions put citations in the message or model_extra
        elif hasattr(response.choices[0].message, 'model_extra'):
            extra = response.choices[0].message.model_extra or {}
            if 'citations' in extra:
                citations = list(extra['citations'])

        # Token usage
        prompt_tokens = 0
        completion_tokens = 0
        tokens_used = 0

        if hasattr(response, 'usage') and response.usage:
            prompt_tokens = getattr(response.usage, 'prompt_tokens', 0) or 0
            completion_tokens = getattr(response.usage, 'completion_tokens', 0) or 0
            tokens_used = getattr(response.usage, 'total_tokens', 0) or (prompt_tokens + completion_tokens)
        else:
            prompt_tokens = len(prompt_text.split())
            completion_tokens = len(response_text.split())
            tokens_used = prompt_tokens + completion_tokens

        return ProviderResponse(
            text=response_text,
            tokens_used=tokens_used,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            model=model,
            provider=self.name,
            citations=citations,
        )

    def calculate_cost(
        self,
        model: str,
        prompt_tokens: int,
        completion_tokens: int,
    ) -> Decimal:
        pricing = self.MODEL_PRICING.get(model)
        if pricing is None:
            logger.warning("Unknown Perplexity model '%s' -- using sonar pricing.", model)
            pricing = self.MODEL_PRICING['sonar']

        prompt_cost = Decimal(prompt_tokens) / Decimal('1000000') * pricing['prompt_cost_per_1m']
        completion_cost = Decimal(completion_tokens) / Decimal('1000000') * pricing['completion_cost_per_1m']
        return prompt_cost + completion_cost


# ---------------------------------------------------------------------------
# Provider Registry
# ---------------------------------------------------------------------------

class ProviderRegistry:
    """
    Central registry that manages all AI providers.

    Reads ``settings.AI_PROVIDER_CONFIG`` to determine which providers and
    models are enabled.  Provides lookups by provider name and aggregated
    model listings.

    Usage::

        registry = ProviderRegistry()
        for provider in registry.get_enabled_providers():
            resp = provider.execute_prompt(...)

        openai_provider = registry.get_provider('openai')
        all_models = registry.get_all_enabled_models()
    """

    # Map from provider name to provider class
    _PROVIDER_CLASSES: Dict[str, type] = {
        'openai': OpenAIProvider,
        'gemini': GeminiProvider,
        'anthropic': AnthropicProvider,
        'perplexity': PerplexityProvider,
    }

    def __init__(self) -> None:
        self._providers: Dict[str, AIProvider] = {}
        self._initialized = False
        self._lock = threading.Lock()

    def _ensure_initialized(self) -> None:
        """Lazy-initialise providers from Django settings (once)."""
        if self._initialized:
            return
        with self._lock:
            if self._initialized:
                return
            self._init_providers()
            self._initialized = True

    def _init_providers(self) -> None:
        """
        Instantiate provider objects for every entry in
        ``settings.AI_PROVIDER_CONFIG``.
        """
        config: Dict[str, Any] = getattr(settings, 'AI_PROVIDER_CONFIG', {})

        for provider_name, provider_cls in self._PROVIDER_CLASSES.items():
            provider_config = config.get(provider_name, {})
            if not provider_config.get('enabled', False):
                logger.debug("Provider '%s' is disabled in AI_PROVIDER_CONFIG.", provider_name)
                continue

            try:
                provider = provider_cls()
                if provider.is_configured:
                    self._providers[provider_name] = provider
                    logger.info(
                        "Provider '%s' (%s) registered and configured.",
                        provider_name, provider.display_name,
                    )
                else:
                    logger.warning(
                        "Provider '%s' is enabled but not configured "
                        "(missing API key or library). Skipping.",
                        provider_name,
                    )
            except Exception as exc:
                logger.error(
                    "Failed to initialise provider '%s': %s",
                    provider_name, exc, exc_info=True,
                )

    # -- Public API ---------------------------------------------------------

    def get_enabled_providers(self) -> List[AIProvider]:
        """Return all enabled and configured providers."""
        self._ensure_initialized()
        return list(self._providers.values())

    def get_provider(self, name: str) -> Optional[AIProvider]:
        """Return a specific provider by name, or None if not available."""
        self._ensure_initialized()
        return self._providers.get(name)

    def get_all_enabled_models(self) -> List[dict]:
        """
        Return a flat list of all enabled models across all providers.

        Each entry::

            {
                'provider': 'openai',
                'model': 'gpt-4o-mini',
                'display_name': 'GPT-4o Mini',
                'tier': 'A',
            }

        Only models whose provider is enabled *and* configured, and whose
        individual model entry is enabled in ``AI_PROVIDER_CONFIG``, are
        included.
        """
        self._ensure_initialized()

        config: Dict[str, Any] = getattr(settings, 'AI_PROVIDER_CONFIG', {})
        result: List[dict] = []

        for provider_name, provider in self._providers.items():
            provider_config = config.get(provider_name, {})
            enabled_models_config = provider_config.get('models', {})

            for model_info in provider.get_available_models():
                model_name = model_info['model']
                model_config = enabled_models_config.get(model_name, {})

                if not model_config.get('enabled', True):
                    continue

                result.append({
                    'provider': provider_name,
                    'model': model_name,
                    'display_name': model_info.get('display_name', model_name),
                    'tier': model_config.get('tier', model_info.get('tier', 'A')),
                })

        return result

    def get_default_model(self, provider_name: str) -> Optional[str]:
        """
        Return the default model for a given provider from config,
        or None if the provider is not available.
        """
        self._ensure_initialized()

        if provider_name not in self._providers:
            return None

        config: Dict[str, Any] = getattr(settings, 'AI_PROVIDER_CONFIG', {})
        provider_config = config.get(provider_name, {})
        return provider_config.get('default_model')
