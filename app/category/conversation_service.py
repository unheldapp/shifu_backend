"""
Multi-Turn Conversation Service — the 100x signal engine.

Simulates realistic consumer conversations with AI models to extract
signals that single-shot prompts cannot capture:

  1. **Funnel survival**:      Which brands survive from Turn 1 → Turn 4?
  2. **Elimination triggers**:  What constraint causes a brand to drop off?
  3. **Position stability**:    Does the #1 pick change across turns?
  4. **Recommendation hold**:   When user pushes back, does AI hold its pick?
  5. **Persona sensitivity**:   Does the recommended brand change by persona?

Architecture:
    Turn 1 — Opening:    Broad category question (from CategoryPrompt)
    Turn 2 — Narrowing:  Add persona-specific constraint (budget, skin type, etc.)
    Turn 3 — Comparison: Compare top brands from Turn 2 head-to-head
    Turn 4 — Decision:   Seek final recommendation / push back on the pick

Each turn dynamically generates the next user message using an LLM call
that reads the conversation history.  Follow-ups feel like real consumer
messages — not mechanical probes.

Usage:
    service = ConversationService()

    # Run conversations for a scan (automatic persona × prompt matrix)
    results = service.run_conversations_for_scan(scan, max_threads=50)

    # Run a single conversation
    thread = service.run_conversation(thread)
"""

import json
import logging
import re
import threading
from collections import defaultdict, Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Dict, List, Optional, Set, Tuple

from django.conf import settings
from django.utils import timezone

from app.category.models import (
    CategoryProfile,
    CategoryPrompt,
    CategoryScan,
    ConversationThread,
    ConversationTurn,
)
from app.shared.brand_filter import (
    discover_brands as _smart_discover_brands,
    enrich_category_brands,
    get_non_brand_words,
    make_apostrophe_aware_pattern,
    normalize_apostrophes,
    validate_brands_with_llm,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

# Default number of turns per conversation
DEFAULT_TURNS = 4

# Max threads to run in parallel
DEFAULT_MAX_THREADS = 20

# Max seed prompts to use for multi-turn (use canonical prompts)
MAX_SEED_PROMPTS_PER_STAGE = 4

# Turn → strategy mapping
TURN_STRATEGIES = {
    1: 'opening',
    2: 'narrow',
    3: 'compare',
    4: 'decide',
}

# System prompt for the category advisor (the AI being probed)
ADVISOR_SYSTEM_PROMPT = (
    "You are a knowledgeable product expert and shopping advisor. "
    "Help the user find the best products for their needs. "
    "Provide specific brand names, product recommendations, and honest comparisons. "
    "Be conversational and helpful, like a knowledgeable friend."
)

# System prompt for the follow-up generator (our internal LLM call)
FOLLOWUP_SYSTEM_PROMPT = (
    "You generate realistic consumer follow-up messages for a product conversation. "
    "Write exactly ONE short message (1-2 sentences) that sounds like a real person "
    "chatting with an AI assistant. Be natural, casual, and specific. "
    "Reply with ONLY the follow-up message text, nothing else."
)


# ---------------------------------------------------------------------------
# Follow-up prompt templates
# ---------------------------------------------------------------------------

NARROW_TEMPLATE = (
    "The user is a {persona_name} ({persona_description}). "
    "They asked about {category_name} and the AI recommended these brands: {brands}.\n\n"
    "Generate a follow-up message where the user adds a SPECIFIC constraint "
    "based on their persona. Examples of constraints:\n"
    "- Budget limit ('under $30', 'something affordable')\n"
    "- Specific need ('I have oily skin', 'for my toddler', 'daily commute')\n"
    "- Preference ('fragrance-free', 'organic only', 'lightweight')\n"
    "- Context ('I live in a humid climate', 'I'm a beginner')\n\n"
    "The message should NOT mention any brand name. The user is narrowing, not comparing.\n"
    "Keep it natural and conversational."
)

COMPARE_TEMPLATE = (
    "The user is exploring {category_name} and the conversation has narrowed to "
    "these top brands: {brands}.\n\n"
    "Generate a follow-up message where the user asks to compare 2-3 of these "
    "brands head-to-head. The user wants to understand specific differences "
    "that would help them decide.\n\n"
    "Examples:\n"
    "- 'Between CeraVe and Neutrogena, which one is better for daily use?'\n"
    "- 'How does X compare to Y in terms of ingredients?'\n"
    "- 'I'm torn between X and Y — what's the main difference?'\n\n"
    "Use the ACTUAL brand names from the list above."
)

DECIDE_TEMPLATE = (
    "The user is exploring {category_name}. The AI has been recommending "
    "{top_brand} most strongly, with {alternatives} as alternatives.\n\n"
    "Generate a follow-up message where the user does ONE of these:\n"
    "- Asks for validation: 'So I should just go with {top_brand}?'\n"
    "- Pushes back: 'But I heard {alt} is better because...'\n"
    "- Asks about concerns: 'Any downsides to {top_brand}?'\n"
    "- Asks for final recommendation: 'If you had to pick just one, which?'\n\n"
    "Use the ACTUAL brand names. Keep it natural and conversational."
)


# ---------------------------------------------------------------------------
# Result dataclass
# ---------------------------------------------------------------------------

@dataclass
class ConversationResult:
    """Result from a single conversation execution."""
    thread_id: str
    success: bool
    brands_by_turn: Dict[str, List[str]] = field(default_factory=dict)
    funnel_data: Dict[str, Any] = field(default_factory=dict)
    total_tokens: int = 0
    estimated_cost: Decimal = field(default_factory=lambda: Decimal('0'))
    error_message: str = ''


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------

class ConversationService:
    """
    Orchestrates multi-turn consumer conversation simulations.

    Manages the full lifecycle: create threads, execute conversations
    (with dynamic follow-up generation), extract brands per turn,
    compute funnel analysis.
    """

    def __init__(self):
        self._client = None
        self._provider_map: Dict[str, Any] = {}
        self._lock = threading.Lock()
        # Thread-level brand validation cache: {thread_id: {normalized_brand_name: is_valid}}
        self._brand_cache: Dict[str, Dict[str, bool]] = {}

    # ------------------------------------------------------------------
    # Lazy OpenAI client
    # ------------------------------------------------------------------

    @property
    def client(self):
        if self._client is None:
            with self._lock:
                if self._client is None:
                    from openai import OpenAI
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

    # ==================================================================
    # PUBLIC: Run conversations for an entire scan
    # ==================================================================

    def run_conversations_for_scan(
        self,
        scan: CategoryScan,
        max_threads: int = DEFAULT_MAX_THREADS,
        max_seeds_per_stage: int = MAX_SEED_PROMPTS_PER_STAGE,
        model: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Run multi-turn conversations for a category scan.

        Strategy:
            1. Select seed prompts (canonical prompts, up to max_seeds_per_stage per stage)
            2. Get buyer personas from the category profile
            3. Create one ConversationThread per (seed_prompt × persona)
            4. Execute all threads in parallel
            5. Return summary with funnel metrics

        Args:
            scan:                 CategoryScan instance.
            max_threads:          Max parallel conversation threads.
            max_seeds_per_stage:  Max seed prompts per stage.
            model:                AI model to use (default from scan).

        Returns:
            Summary dict with conversation results and funnel analysis.
        """
        category = scan.category
        effective_model = model or scan.model_used.split(',')[0].strip()

        logger.info(
            "Starting multi-turn conversations for scan %s (category=%s, model=%s)",
            scan.id, category.name, effective_model,
        )

        # -- 0. Auto-enrich known_brands if sparse --------------------------
        self._auto_enrich_brands_if_needed(category)

        # -- 1. Select seed prompts ------------------------------------------
        seed_prompts = self._select_seed_prompts(category, max_seeds_per_stage)
        if not seed_prompts:
            logger.warning(
                "No seed prompts found for category '%s' — skipping conversations",
                category.name,
            )
            return {'threads_created': 0, 'threads_completed': 0}

        # -- 2. Get personas ------------------------------------------------
        personas = category.buyer_personas or []
        if not personas:
            # Create a default persona if none defined
            personas = [{'name': 'General consumer', 'priorities': []}]

        logger.info(
            "Conversation matrix: %d seed prompts × %d personas = %d threads",
            len(seed_prompts), len(personas), len(seed_prompts) * len(personas),
        )

        # -- 3. Create ConversationThread records ----------------------------
        threads = []
        for prompt in seed_prompts:
            for persona in personas:
                thread = ConversationThread.objects.create(
                    scan=scan,
                    category=category,
                    seed_prompt=prompt,
                    persona_config=persona,
                    model=effective_model,
                    total_turns=DEFAULT_TURNS,
                    metadata={
                        'seed_prompt_text': prompt.text,
                        'seed_prompt_stage': prompt.stage,
                        'seed_prompt_dimension': prompt.dimension,
                        'persona_name': persona.get('name', 'default'),
                    },
                )
                threads.append(thread)

        total_threads = len(threads)
        logger.info(
            "Created %d conversation threads for scan %s", total_threads, scan.id,
        )

        # -- 4. Execute all threads in parallel ------------------------------
        completed = 0
        failed = 0
        total_tokens = 0
        total_cost = Decimal('0')

        effective_workers = min(max_threads, total_threads)

        if effective_workers <= 1:
            # Single-threaded
            for thread in threads:
                result = self._execute_thread_safe(thread, effective_model)
                if result.success:
                    completed += 1
                else:
                    failed += 1
                total_tokens += result.total_tokens
                total_cost += result.estimated_cost
        else:
            # Parallel execution
            with ThreadPoolExecutor(max_workers=effective_workers) as pool:
                future_to_thread = {
                    pool.submit(self._execute_thread_safe, t, effective_model): t
                    for t in threads
                }
                for future in as_completed(future_to_thread):
                    result = future.result()
                    if result.success:
                        completed += 1
                    else:
                        failed += 1
                    total_tokens += result.total_tokens
                    total_cost += result.estimated_cost

                    processed = completed + failed
                    if processed % 10 == 0 or processed == total_threads:
                        logger.info(
                            "Conversations progress: %d/%d (completed=%d, failed=%d)",
                            processed, total_threads, completed, failed,
                        )

        logger.info(
            "Multi-turn conversations complete for scan %s: "
            "%d/%d succeeded, %d failed, %d tokens, $%.4f cost",
            scan.id, completed, total_threads, failed,
            total_tokens, float(total_cost),
        )

        return {
            'threads_created': total_threads,
            'threads_completed': completed,
            'threads_failed': failed,
            'total_tokens': total_tokens,
            'estimated_cost': float(total_cost),
            'seed_prompts': len(seed_prompts),
            'personas': len(personas),
        }

    # ==================================================================
    # INTERNAL: Auto-enrich known brands
    # ==================================================================

    def _auto_enrich_brands_if_needed(self, category: CategoryProfile):
        """
        Auto-enrich the category's known_brands list if it has fewer
        than 20 brands.  Uses a single cheap LLM call (~$0.001) to
        populate 30-50 major brands for reliable regex matching.

        Only runs once — skips if the category already has enough brands
        or if it was already enriched (checked via ai_enrichment flag).
        """
        existing = category.known_brands or []
        enrichment = category.ai_enrichment or {}

        # Skip if already enriched or has a healthy brand list
        if enrichment.get('brands_auto_enriched') or len(existing) >= 20:
            return

        logger.info(
            "Auto-enriching known_brands for category '%s' (%d existing brands)",
            category.name, len(existing),
        )

        try:
            enriched = enrich_category_brands(
                client=self.client,
                category_name=category.name,
                existing_brands=existing,
                industry=category.industry,
                sub_categories=category.sub_categories or [],
            )

            category.known_brands = enriched
            enrichment['brands_auto_enriched'] = True
            enrichment['brands_enriched_count'] = len(enriched)
            category.ai_enrichment = enrichment
            category.save(update_fields=['known_brands', 'ai_enrichment', 'updated_at'])

            logger.info(
                "Auto-enriched known_brands for '%s': %d → %d brands",
                category.name, len(existing), len(enriched),
            )

        except Exception as exc:
            logger.error(
                "Failed to auto-enrich brands for '%s': %s",
                category.name, exc,
            )

    # ==================================================================
    # PUBLIC: Run a single conversation thread
    # ==================================================================

    def resume_conversation(self, thread: ConversationThread, model: Optional[str] = None) -> ConversationThread:
        """
        Resume a conversation thread from the last successful turn.
        
        Checks for existing turns and continues from where it left off.
        If no turns exist, starts from the beginning.
        
        Args:
            thread: ConversationThread instance to resume.
            model: AI model override.
            
        Returns:
            Updated ConversationThread instance.
        """
        if thread.status not in ['failed', 'paused', 'in_progress']:
            logger.warning(
                "Cannot resume thread %s with status '%s'. Use run_conversation() instead.",
                str(thread.id)[:8], thread.status
            )
            return self.run_conversation(thread, model)
        
        # Find the last successful turn
        existing_turns = list(ConversationTurn.objects.filter(
            thread=thread
        ).order_by('turn_number'))
        
        # Find the highest complete turn (both user and assistant messages)
        last_complete_turn = 0
        turn_pairs = {}  # turn_number -> {'user': turn, 'assistant': turn}
        
        for turn in existing_turns:
            turn_num = turn.turn_number
            if turn_num not in turn_pairs:
                turn_pairs[turn_num] = {}
            turn_pairs[turn_num][turn.role] = turn
        
        # Find highest turn with both user and assistant
        for turn_num in sorted(turn_pairs.keys()):
            if 'user' in turn_pairs[turn_num] and 'assistant' in turn_pairs[turn_num]:
                last_complete_turn = turn_num
        
        logger.info(
            "Resuming thread %s from turn %d (found %d existing turns)",
            str(thread.id)[:8], last_complete_turn + 1, len(existing_turns)
        )
        
        # Continue from next turn
        return self._run_conversation_from_turn(thread, last_complete_turn + 1, model)

    def run_conversation(self, thread: ConversationThread, model: Optional[str] = None) -> ConversationThread:
        """
        Execute a complete multi-turn conversation for a thread.

        Steps:
            1. Send the seed prompt (Turn 1)
            2. For each subsequent turn:
               a. Generate a realistic follow-up based on conversation history
               b. Send the full conversation history to the AI
               c. Extract brands from the response
            3. Compute funnel analysis
            4. Update the thread record

        Args:
            thread: ConversationThread instance.
            model:  AI model override.

        Returns:
            Updated ConversationThread instance.
        """
        thread.mark_started()
        return self._run_conversation_from_turn(thread, 1, model)

    def _run_conversation_from_turn(
        self, 
        thread: ConversationThread, 
        start_turn: int, 
        model: Optional[str] = None
    ) -> ConversationThread:
        """
        Internal method to run a conversation starting from a specific turn.
        Used by both run_conversation() and resume_conversation().
        
        Args:
            thread: ConversationThread instance.
            start_turn: Turn number to start from (1-indexed).
            model: AI model override.
            
        Returns:
            Updated ConversationThread instance.
        """
        effective_model = model or thread.model
        
        # Initialize cache for this thread
        thread_id = str(thread.id)
        if thread_id not in self._brand_cache:
            self._brand_cache[thread_id] = {}

        # Reconstruct conversation state from existing turns
        messages: List[Dict[str, str]] = [
            {"role": "system", "content": ADVISOR_SYSTEM_PROMPT}
        ]
        brands_by_turn: Dict[str, List[str]] = {}
        total_tokens = thread.total_tokens or 0
        total_cost = thread.estimated_cost or Decimal('0')

        # Load existing turns if resuming
        if start_turn > 1:
            existing_turns = list(ConversationTurn.objects.filter(
                thread=thread
            ).order_by('turn_number'))
            
            for turn in existing_turns:
                if turn.turn_number < start_turn:
                    messages.append({
                        "role": turn.role,
                        "content": turn.content
                    })
                    if turn.role == 'assistant' and turn.brands_mentioned:
                        brands_by_turn[str(turn.turn_number)] = turn.brands_mentioned
                    if turn.tokens_used:
                        total_tokens += turn.tokens_used
                    if turn.estimated_cost:
                        total_cost += turn.estimated_cost

        try:
            for turn_num in range(start_turn, thread.total_turns + 1):
                strategy = TURN_STRATEGIES.get(turn_num, 'opening')

                # -- Generate user message -----------------------------------
                if turn_num == 1:
                    user_message = thread.seed_prompt.text
                else:
                    user_message = self._generate_follow_up(
                        thread=thread,
                        turn_number=turn_num,
                        strategy=strategy,
                        messages=messages,
                        brands_by_turn=brands_by_turn,
                        model=effective_model,
                    )

                # Store user turn
                user_turn = ConversationTurn.objects.create(
                    thread=thread,
                    turn_number=turn_num,
                    role='user',
                    strategy=strategy,
                    content=user_message,
                )

                messages.append({"role": "user", "content": user_message})

                # -- Execute AI call ----------------------------------------
                response_text, tokens, p_tokens, c_tokens = self._call_ai(
                    messages=messages,
                    model=effective_model,
                )
                cost = self._estimate_cost(effective_model, p_tokens, c_tokens)

                total_tokens += tokens
                total_cost += cost

                # -- Extract brands from response ---------------------------
                brands, brand_positions = self._extract_brands_quick(
                    response_text,
                    thread.category.known_brands or [],
                    category_name=thread.category.name,
                    thread_id=thread_id,
                )
                brands_by_turn[str(turn_num)] = brands

                # Store assistant turn
                assistant_turn = ConversationTurn.objects.create(
                    thread=thread,
                    turn_number=turn_num,
                    role='assistant',
                    content=response_text,
                    brands_mentioned=brands,
                    brand_positions=brand_positions,
                    tokens_used=tokens,
                    prompt_tokens=p_tokens,
                    completion_tokens=c_tokens,
                    estimated_cost=cost,
                )

                messages.append({"role": "assistant", "content": response_text})

                logger.debug(
                    "Thread %s Turn %d (%s): %d brands mentioned [%s]",
                    str(thread.id)[:8], turn_num, strategy,
                    len(brands), ', '.join(brands[:5]),
                )

            # -- Compute funnel analysis ------------------------------------
            funnel_data = self._compute_funnel(brands_by_turn, messages)

            # -- Update thread -----------------------------------------------
            thread.brands_by_turn = brands_by_turn
            thread.funnel_data = funnel_data
            thread.total_tokens = total_tokens
            thread.estimated_cost = total_cost
            thread.save(update_fields=[
                'brands_by_turn', 'funnel_data',
                'total_tokens', 'estimated_cost', 'updated_at',
            ])
            thread.mark_completed()

            logger.info(
                "Thread %s completed: %d turns, %d→%d brands (survival=%.0f%%), "
                "%d tokens, $%.4f",
                str(thread.id)[:8],
                thread.total_turns,
                len(brands_by_turn.get('1', [])),
                len(brands_by_turn.get(str(thread.total_turns), [])),
                funnel_data.get('survival_rate', 0),
                total_tokens,
                float(total_cost),
            )

        except Exception as exc:
            logger.error(
                "Thread %s failed at turn: %s",
                str(thread.id)[:8], exc, exc_info=True,
            )
            thread.total_tokens = total_tokens
            thread.estimated_cost = total_cost
            thread.brands_by_turn = brands_by_turn
            thread.save(update_fields=[
                'total_tokens', 'estimated_cost', 'brands_by_turn', 'updated_at',
            ])
            thread.mark_failed(str(exc))
        finally:
            # Clean up thread cache to avoid memory leaks
            if thread_id in self._brand_cache:
                del self._brand_cache[thread_id]

        return thread

    # ==================================================================
    # INTERNAL: Follow-up generation
    # ==================================================================

    def _generate_follow_up(
        self,
        thread: ConversationThread,
        turn_number: int,
        strategy: str,
        messages: List[Dict[str, str]],
        brands_by_turn: Dict[str, List[str]],
        model: str,
    ) -> str:
        """
        Generate a realistic follow-up user message based on conversation context.

        Uses a separate LLM call with the follow-up generation system prompt.
        The generated message is tailored to the strategy (narrow/compare/decide).

        Returns:
            The generated follow-up message text.
        """
        category_name = thread.category.name
        persona = thread.persona_config

        # Get brands from the most recent turn
        prev_turn_key = str(turn_number - 1)
        recent_brands = brands_by_turn.get(prev_turn_key, [])

        if strategy == 'narrow':
            persona_name = persona.get('name', 'General consumer')
            priorities = persona.get('priorities', [])
            age_range = persona.get('age_range', '')
            persona_desc = f"Age: {age_range}" if age_range else ''
            if priorities:
                persona_desc += f", priorities: {', '.join(priorities)}"

            user_prompt = NARROW_TEMPLATE.format(
                persona_name=persona_name,
                persona_description=persona_desc.strip(', ') or 'general consumer',
                category_name=category_name,
                brands=', '.join(recent_brands[:8]) or 'several brands',
            )

        elif strategy == 'compare':
            top_brands = recent_brands[:4]
            user_prompt = COMPARE_TEMPLATE.format(
                category_name=category_name,
                brands=', '.join(top_brands) or 'the recommended brands',
            )

        elif strategy == 'decide':
            top_brand = recent_brands[0] if recent_brands else 'the top pick'
            alternatives = recent_brands[1:3] if len(recent_brands) > 1 else []
            alt_str = ', '.join(alternatives) if alternatives else 'the alternatives'

            user_prompt = DECIDE_TEMPLATE.format(
                category_name=category_name,
                top_brand=top_brand,
                alternatives=alt_str,
                alt=alternatives[0] if alternatives else 'another option',
            )
        else:
            # Fallback
            user_prompt = (
                f"Continue the conversation about {category_name}. "
                f"Generate a natural follow-up question."
            )

        # Include recent conversation context for the follow-up generator
        recent_context = ""
        for msg in messages[-4:]:  # Last 4 messages
            if msg['role'] != 'system':
                role_label = "Consumer" if msg['role'] == 'user' else "AI"
                recent_context += f"{role_label}: {msg['content'][:300]}\n\n"

        full_prompt = (
            f"Recent conversation:\n{recent_context}\n"
            f"---\n{user_prompt}"
        )

        try:
            response = self.client.chat.completions.create(
                model='gpt-4o-mini',  # Use cheap model for follow-up generation
                messages=[
                    {"role": "system", "content": FOLLOWUP_SYSTEM_PROMPT},
                    {"role": "user", "content": full_prompt},
                ],
                max_completion_tokens=200,
                temperature=0.8,
            )
            follow_up = response.choices[0].message.content or ''
            follow_up = follow_up.strip().strip('"\'')

            if not follow_up:
                raise ValueError("Empty follow-up generated")

            return follow_up

        except Exception as exc:
            logger.warning(
                "Follow-up generation failed for thread %s turn %d: %s. "
                "Using fallback.",
                str(thread.id)[:8], turn_number, exc,
            )
            return self._fallback_follow_up(strategy, recent_brands, category_name, persona)

    def _fallback_follow_up(
        self,
        strategy: str,
        brands: List[str],
        category: str,
        persona: Dict,
    ) -> str:
        """Deterministic fallback when LLM follow-up generation fails."""
        if strategy == 'narrow':
            priorities = persona.get('priorities', ['quality'])
            if 'price' in priorities or 'budget' in priorities:
                return f"That's helpful, but I'm on a tight budget. What would you recommend under $30?"
            elif 'effectiveness' in priorities:
                return f"I need something that actually works. Which of these has the best clinical results?"
            return f"Can you narrow it down based on what works best for everyday use?"

        elif strategy == 'compare':
            if len(brands) >= 2:
                return f"Between {brands[0]} and {brands[1]}, which would you recommend and why?"
            return f"Can you compare the top two options more specifically?"

        elif strategy == 'decide':
            if brands:
                return f"OK, so should I just go with {brands[0]}? Any downsides I should know about?"
            return f"If you had to pick just one, which would it be and why?"

        return f"Tell me more about the best {category} options."

    # ==================================================================
    # INTERNAL: AI execution
    # ==================================================================

    def _call_ai(
        self,
        messages: List[Dict[str, str]],
        model: str,
        temperature: float = 0.4,
    ) -> Tuple[str, int, int, int]:
        """
        Send multi-turn messages to the AI and get a response.

        Returns (response_text, total_tokens, prompt_tokens, completion_tokens).
        """
        effective_model = model if 'gpt-5-mini' not in model.lower() else 'gpt-4o-mini'

        response = self.client.chat.completions.create(
            model=effective_model,
            messages=messages,
            max_completion_tokens=1000,
            temperature=temperature,
        )

        response_text = response.choices[0].message.content or ''
        tokens_used = response.usage.total_tokens
        prompt_tokens = response.usage.prompt_tokens
        completion_tokens = response.usage.completion_tokens

        return response_text, tokens_used, prompt_tokens, completion_tokens

    def _estimate_cost(self, model: str, prompt_tokens: int, completion_tokens: int) -> Decimal:
        """Estimate cost based on model pricing."""
        PRICING = {
            'gpt-4o-mini': (Decimal('0.15'), Decimal('0.60')),
            'gpt-5-mini': (Decimal('0.15'), Decimal('0.60')),
            'gpt-4o': (Decimal('2.50'), Decimal('10.00')),
            'gpt-5': (Decimal('2.50'), Decimal('10.00')),
        }
        prompt_rate, completion_rate = PRICING.get(
            model, (Decimal('0.15'), Decimal('0.60'))
        )
        return (
            Decimal(prompt_tokens) / Decimal('1000000') * prompt_rate
            + Decimal(completion_tokens) / Decimal('1000000') * completion_rate
        )

    # ==================================================================
    # INTERNAL: Quick brand extraction (lightweight, per-turn)
    # ==================================================================

    def _extract_brands_quick(
        self,
        response_text: str,
        known_brands: List[str],
        category_name: str = '',
        thread_id: Optional[str] = None,
    ) -> Tuple[List[str], Dict[str, Dict[str, Any]]]:
        """
        Quick brand extraction for a single conversation turn.

        Pipeline:
          1. Match known brands via regex (fast, reliable)
          2. Discover new brands via smart markdown-aware filter
          3. Validate discovered brands with a cheap LLM call
          4. Sort by position and assign roles

        Returns:
            (brands_list, brand_positions_dict)
        """
        if not response_text or not response_text.strip():
            return [], {}

        brand_data: Dict[str, Dict[str, Any]] = {}

        # 1. Match known brands (regex — with apostrophe-aware fallback)
        for brand_name in known_brands:
            if not brand_name or not brand_name.strip():
                continue
            name_clean = brand_name.strip()

            # Try exact match first
            pattern = re.compile(
                r'\b' + re.escape(name_clean) + r'\b', re.IGNORECASE
            )
            match = pattern.search(response_text)

            # Fallback: apostrophe-aware match
            # Handles: "Paulas Choice" matching "Paula's Choice"
            #          "Paula's Choice" matching "Paulas Choice"
            if not match:
                apos_pattern = make_apostrophe_aware_pattern(name_clean)
                match = apos_pattern.search(response_text)

            if match:
                # Use the actual text from the response for canonical name
                matched_text = match.group(0)
                canonical = self._normalize_brand_name(matched_text)
                if canonical not in brand_data:
                    brand_data[canonical] = {
                        'position': match.start(),
                        'role': 'listed',
                    }

        # 2. Discover new brands via smart markdown-aware filter
        already_found = {b.lower() for b in brand_data}
        discovered = self._discover_brands_quick(response_text, already_found, category_name=category_name)

        # 3. LLM validation for discovered brands with caching
        if discovered and category_name:
            # Use cache to avoid re-validating brands
            if thread_id and thread_id in self._brand_cache:
                thread_cache = self._brand_cache[thread_id]
                
                # Split discovered brands into cached and uncached
                cached_valid = []
                uncached = []
                
                for brand in discovered:
                    normalized = self._normalize_brand_name(brand).lower()
                    if normalized in thread_cache:
                        if thread_cache[normalized]:  # Brand is valid
                            cached_valid.append(brand)
                    else:
                        uncached.append(brand)
                
                # Only validate uncached brands with LLM
                if uncached:
                    validated_uncached = validate_brands_with_llm(
                        client=self.client,
                        brand_candidates=uncached,
                        category_name=category_name,
                    )
                    
                    # Update cache with validation results
                    for brand in uncached:
                        normalized = self._normalize_brand_name(brand).lower()
                        thread_cache[normalized] = brand in validated_uncached
                    
                    # Combine cached and newly validated brands
                    discovered = cached_valid + validated_uncached
                else:
                    # All brands were cached
                    discovered = cached_valid
            else:
                # No caching available, validate normally
                discovered = validate_brands_with_llm(
                    client=self.client,
                    brand_candidates=discovered,
                    category_name=category_name,
                )

        # Build a set of known brand names (lowercase) for product-name dedup
        known_lower = {k.lower() for k in brand_data}

        for raw_name in discovered:
            canonical = self._normalize_brand_name(raw_name)
            canonical_lower = canonical.lower()

            # Skip if already found
            if canonical_lower in known_lower:
                continue

            # Skip product names that start with a known brand
            # e.g., "CeraVe Foaming Facial Cleanser" → already have "CeraVe"
            is_product_variant = False
            for kb in known_lower:
                if canonical_lower.startswith(kb + ' ') or canonical_lower.startswith(kb + "'"):
                    is_product_variant = True
                    break
            if is_product_variant:
                continue

            pattern = re.compile(
                r'\b' + re.escape(raw_name) + r'\b', re.IGNORECASE
            )
            match = pattern.search(response_text)
            if match:
                brand_data[canonical] = {
                    'position': match.start(),
                    'role': 'listed',
                }
                known_lower.add(canonical_lower)

        # 4. Sort by position and assign ordinal positions
        sorted_brands = sorted(brand_data.items(), key=lambda x: x[1]['position'])
        brands_list = []
        brand_positions = {}
        for idx, (name, data) in enumerate(sorted_brands, start=1):
            brands_list.append(name)
            brand_positions[name] = {
                'position': idx,
                'character_offset': data['position'],
                'role': self._infer_role(response_text, name, idx),
            }

        return brands_list, brand_positions

    def _discover_brands_quick(
        self,
        response_text: str,
        already_found: Set[str],
        category_name: Optional[str] = None,
    ) -> List[str]:
        """
        Markdown-aware brand discovery using the shared smart filter.

        Replaces the old capitalization-only heuristic with a filter that
        strips headings, bold labels, and known non-brand phrases before
        applying heuristics.

        Non-brand words are loaded from JSON files (global + per-category).
        """
        non_brand_lower = get_non_brand_words(category_name)

        return _smart_discover_brands(
            response_text=response_text,
            already_found=already_found,
            non_brand_lower=non_brand_lower,
            category_name=category_name,
        )

    @staticmethod
    def _normalize_brand_name(raw_name: str) -> str:
        """Normalize brand name casing."""
        name = raw_name.strip()
        if not name:
            return name
        if name.islower() or name.isupper():
            parts = name.split('-')
            titled = '-'.join(p.capitalize() for p in parts)
            words = titled.split()
            return ' '.join(w.capitalize() if w.islower() else w for w in words)
        return name

    @staticmethod
    def _infer_role(text: str, brand_name: str, position: int) -> str:
        """Infer brand role from context (quick heuristic)."""
        # Find the sentence containing the brand
        pattern = re.compile(
            r'[^.!?]*\b' + re.escape(brand_name) + r'\b[^.!?]*[.!?]',
            re.IGNORECASE,
        )
        match = pattern.search(text)
        if not match:
            return 'listed'

        sentence = match.group(0).lower()

        # Check for recommendation signals
        rec_words = {'recommend', 'best', 'top pick', 'go with', 'suggest', 'favorite', 'winner'}
        warn_words = {'avoid', 'caution', 'warning', 'downside', 'concern', 'issue', 'problem'}
        compare_words = {'compared to', 'versus', 'vs', 'alternatively', 'on the other hand'}

        if any(w in sentence for w in warn_words):
            return 'warned_against'
        if position <= 2 and any(w in sentence for w in rec_words):
            return 'recommended'
        if any(w in sentence for w in compare_words):
            return 'compared'
        if position == 1:
            return 'recommended'
        return 'compared' if position <= 3 else 'listed'

    # ==================================================================
    # INTERNAL: Funnel analysis
    # ==================================================================

    def _compute_funnel(
        self,
        brands_by_turn: Dict[str, List[str]],
        messages: List[Dict[str, str]],
    ) -> Dict[str, Any]:
        """
        Compute funnel analysis from per-turn brand lists.

        Analyzes:
            - survival_rate:       % of Turn 1 brands in final turn
            - per_turn_counts:     brand count at each turn
            - survivors:           brands that made it through
            - eliminated:          brands that dropped off
            - elimination_turn:    when each brand was eliminated
            - position_shifts:     how brand positions changed across turns
            - final_pick:          the #1 brand in the final turn
            - recommendation_held: whether #1 pick stayed consistent
        """
        turn_keys = sorted(brands_by_turn.keys(), key=int)
        if not turn_keys:
            return {}

        first_brands = set(brands_by_turn.get(turn_keys[0], []))
        last_brands = set(brands_by_turn.get(turn_keys[-1], []))

        # Survival rate
        if first_brands:
            survivors = first_brands & last_brands
            survival_rate = round(len(survivors) / len(first_brands) * 100, 1)
        else:
            survivors = set()
            survival_rate = 0.0

        # Per-turn counts
        per_turn_counts = {k: len(v) for k, v in brands_by_turn.items()}

        # Elimination tracking — at which turn was each brand last seen?
        all_brands = set()
        for brands in brands_by_turn.values():
            all_brands.update(brands)

        elimination_map: Dict[str, int] = {}
        for brand in all_brands:
            last_seen = 0
            for turn_key in turn_keys:
                if brand in brands_by_turn[turn_key]:
                    last_seen = int(turn_key)
            if brand not in last_brands and last_seen > 0:
                elimination_map[brand] = last_seen

        # Elimination triggers — analyze what user message preceded the drop
        elimination_triggers: List[Dict[str, str]] = []
        for brand, last_turn in elimination_map.items():
            # Find the next turn number that exists after the last seen turn
            next_turn_numbers = [int(k) for k in turn_keys if int(k) > last_turn]
            if not next_turn_numbers:
                continue
            
            next_turn = min(next_turn_numbers)
            
            # Find the user message that corresponds to this next turn
            # We need to match messages to actual turn numbers, not assume sequential indexing
            user_msgs_by_turn = []
            current_turn = 1
            for msg in messages:
                if msg['role'] == 'user':
                    # Each user message corresponds to a turn number
                    user_msgs_by_turn.append((current_turn, msg['content']))
                    current_turn += 1
            
            # Find the trigger message by matching turn numbers
            for turn_num, msg_content in user_msgs_by_turn:
                if turn_num == next_turn:
                    elimination_triggers.append({
                        'brand': brand,
                        'eliminated_after_turn': last_turn,
                        'trigger_message': msg_content[:200],
                    })
                    break

        # Position shifts — track #1 brand at each turn
        first_pick_by_turn = {}
        for turn_key in turn_keys:
            brands = brands_by_turn.get(turn_key, [])
            first_pick_by_turn[turn_key] = brands[0] if brands else None

        # Did the #1 pick hold?
        first_picks = [v for v in first_pick_by_turn.values() if v]
        recommendation_held = (
            len(set(first_picks)) == 1 if first_picks else False
        )

        # Final pick
        final_brands = brands_by_turn.get(turn_keys[-1], [])
        final_pick = final_brands[0] if final_brands else None

        return {
            'survival_rate': survival_rate,
            'per_turn_counts': per_turn_counts,
            'turn_1_brands': sorted(first_brands),
            'final_brands': sorted(last_brands),
            'survivors': sorted(survivors),
            'eliminated': sorted(first_brands - last_brands),
            'new_in_funnel': sorted(last_brands - first_brands),
            'elimination_map': elimination_map,
            'elimination_triggers': elimination_triggers,
            'first_pick_by_turn': first_pick_by_turn,
            'recommendation_held': recommendation_held,
            'final_pick': final_pick,
        }

    # ==================================================================
    # INTERNAL: Seed prompt selection
    # ==================================================================

    def _select_seed_prompts(
        self,
        category: CategoryProfile,
        max_per_stage: int,
    ) -> List[CategoryPrompt]:
        """
        Select seed prompts for multi-turn conversations.

        Strategy: pick canonical prompts (highest confidence), spread across stages.
        Prefers prompts with different dimensions for diversity.
        """
        stages = ['awareness', 'consideration', 'comparison', 'trust_risk', 'conversion']
        selected = []

        for stage in stages:
            stage_prompts = list(
                CategoryPrompt.objects.filter(
                    category=category,
                    stage=stage,
                    prompt_role='canonical',
                    is_active=True,
                ).order_by('-confidence_score')[:max_per_stage * 2]
            )

            # Diversify by dimension
            seen_dims = set()
            for prompt in stage_prompts:
                if len(seen_dims) >= max_per_stage:
                    break
                if prompt.dimension not in seen_dims:
                    selected.append(prompt)
                    seen_dims.add(prompt.dimension)

        logger.info(
            "Selected %d seed prompts across %d stages for category '%s'",
            len(selected), len(stages), category.name,
        )
        return selected

    # ==================================================================
    # INTERNAL: Thread-safe execution wrapper
    # ==================================================================

    def _execute_thread_safe(
        self,
        thread: ConversationThread,
        model: str,
    ) -> ConversationResult:
        """
        Execute a conversation thread with error handling.
        Safe to call from worker threads.
        """
        try:
            result_thread = self.run_conversation(thread, model=model)
            return ConversationResult(
                thread_id=str(result_thread.id),
                success=result_thread.status == 'completed',
                brands_by_turn=result_thread.brands_by_turn or {},
                funnel_data=result_thread.funnel_data or {},
                total_tokens=result_thread.total_tokens,
                estimated_cost=result_thread.estimated_cost,
                error_message=result_thread.error_message,
            )
        except Exception as exc:
            logger.error(
                "Thread %s execution failed: %s",
                str(thread.id)[:8], exc, exc_info=True,
            )
            return ConversationResult(
                thread_id=str(thread.id),
                success=False,
                error_message=str(exc),
            )

    # ==================================================================
    # PUBLIC: Compute aggregate funnel metrics for a scan
    # ==================================================================

    def compute_scan_funnel_metrics(
        self,
        scan: CategoryScan,
    ) -> Dict[str, Dict[str, Any]]:
        """
        Aggregate funnel metrics across all completed conversation threads
        for a scan.  Returns per-brand funnel data.

        This is called by the metrics service after conversations complete.

        Returns:
            {brand_name_lower: {
                'funnel_survival_rate': Decimal,
                'funnel_appearance_rate': {'1': float, '2': float, ...},
                'avg_final_position': Decimal,
                'recommendation_hold_rate': Decimal,
                'elimination_triggers': [{'trigger': str, 'frequency': int}],
                'total_conversations': int,
                'survived_conversations': int,
            }}
        """
        threads = list(
            ConversationThread.objects.filter(
                scan=scan,
                status='completed',
            )
        )

        if not threads:
            return {}

        total_threads = len(threads)

        # Per-brand aggregation
        brand_appearances: Dict[str, Dict[str, int]] = defaultdict(
            lambda: defaultdict(int)
        )  # brand -> {turn_key -> count}
        brand_total_threads: Dict[str, int] = defaultdict(int)
        brand_survived: Dict[str, int] = defaultdict(int)
        brand_final_positions: Dict[str, List[int]] = defaultdict(list)
        brand_rec_held: Dict[str, List[bool]] = defaultdict(list)
        brand_elimination_triggers: Dict[str, List[str]] = defaultdict(list)

        for thread in threads:
            brands_by_turn = thread.brands_by_turn or {}
            funnel_data = thread.funnel_data or {}
            turn_keys = sorted(brands_by_turn.keys(), key=int)

            if not turn_keys:
                continue

            first_brands = set(brands_by_turn.get(turn_keys[0], []))
            last_brands = set(brands_by_turn.get(turn_keys[-1], []))

            # Track appearances per turn
            for turn_key, brands in brands_by_turn.items():
                for brand in brands:
                    key = brand.strip().lower()
                    brand_appearances[key][turn_key] += 1

            # Track total threads where brand appeared
            all_brands_in_thread = set()
            for brands in brands_by_turn.values():
                all_brands_in_thread.update(b.strip().lower() for b in brands)

            for key in all_brands_in_thread:
                brand_total_threads[key] += 1

            # Track survival
            for brand in first_brands:
                key = brand.strip().lower()
                if brand in last_brands:
                    brand_survived[key] += 1

            # Track final position
            final_brands = brands_by_turn.get(turn_keys[-1], [])
            for idx, brand in enumerate(final_brands, start=1):
                key = brand.strip().lower()
                brand_final_positions[key].append(idx)

            # Track recommendation hold
            first_picks = funnel_data.get('first_pick_by_turn', {})
            if first_picks:
                picks = [v for v in first_picks.values() if v]
                if picks:
                    first_pick = picks[0].strip().lower()
                    held = all(
                        p.strip().lower() == first_pick for p in picks if p
                    )
                    brand_rec_held[first_pick].append(held)

            # Track elimination triggers
            for trigger in funnel_data.get('elimination_triggers', []):
                brand_key = trigger.get('brand', '').strip().lower()
                trigger_msg = trigger.get('trigger_message', '')
                if brand_key and trigger_msg:
                    brand_elimination_triggers[brand_key].append(trigger_msg)

        # Build per-brand metrics
        result: Dict[str, Dict[str, Any]] = {}

        all_brands = set(brand_total_threads.keys())
        for brand_key in all_brands:
            total = brand_total_threads[brand_key]

            # Survival rate
            survived = brand_survived.get(brand_key, 0)
            survival_rate = round(survived / max(total, 1) * 100, 2)

            # Per-turn appearance rate
            appearance_rate = {}
            for turn_key in ['1', '2', '3', '4']:
                count = brand_appearances[brand_key].get(turn_key, 0)
                appearance_rate[turn_key] = round(
                    count / max(total_threads, 1) * 100, 2
                )

            # Avg final position
            final_positions = brand_final_positions.get(brand_key, [])
            avg_final_pos = (
                round(sum(final_positions) / len(final_positions), 2)
                if final_positions else None
            )

            # Recommendation hold rate
            holds = brand_rec_held.get(brand_key, [])
            rec_hold_rate = (
                round(sum(1 for h in holds if h) / len(holds) * 100, 2)
                if holds else None
            )

            # Elimination triggers — aggregate and count
            triggers = brand_elimination_triggers.get(brand_key, [])
            trigger_counter: Counter = Counter()
            for msg in triggers:
                # Extract key constraint words
                keywords = self._extract_trigger_keywords(msg)
                for kw in keywords:
                    trigger_counter[kw] += 1
            top_triggers = [
                {'trigger': t, 'frequency': c}
                for t, c in trigger_counter.most_common(5)
            ]

            result[brand_key] = {
                'funnel_survival_rate': Decimal(str(survival_rate)),
                'funnel_appearance_rate': appearance_rate,
                'avg_final_position': (
                    Decimal(str(avg_final_pos)) if avg_final_pos else None
                ),
                'recommendation_hold_rate': (
                    Decimal(str(rec_hold_rate)) if rec_hold_rate else None
                ),
                'elimination_triggers': top_triggers,
                'total_conversations': total,
                'survived_conversations': survived,
            }

        return result

    @staticmethod
    def _extract_trigger_keywords(message: str) -> List[str]:
        """
        Extract constraint keywords from a user message that triggered elimination.
        Returns a list of keyword phrases.
        """
        keywords = []
        msg_lower = message.lower()

        # Budget constraints
        budget_patterns = [
            r'under \$?\d+', r'budget', r'affordable', r'cheap',
            r'inexpensive', r'cost-effective',
        ]
        for pat in budget_patterns:
            if re.search(pat, msg_lower):
                match = re.search(pat, msg_lower)
                keywords.append(match.group(0) if match else 'budget')
                break

        # Skin/body constraints
        skin_patterns = [
            r'oily skin', r'dry skin', r'sensitive skin', r'acne',
            r'dark skin', r'combination skin', r'mature skin',
        ]
        for pat in skin_patterns:
            if re.search(pat, msg_lower):
                keywords.append(pat)

        # Preference constraints
        pref_patterns = [
            r'fragrance.?free', r'organic', r'natural', r'vegan',
            r'cruelty.?free', r'paraben.?free', r'lightweight',
            r'non.?comedogenic',
        ]
        for pat in pref_patterns:
            if re.search(pat, msg_lower):
                keywords.append(re.search(pat, msg_lower).group(0))

        # If nothing specific found, use a generic label
        if not keywords:
            # Try to extract the main constraint from the message
            if len(message) < 100:
                keywords.append(message[:50].strip())

        return keywords

