"""
Prompt Versioning Registry
==========================

Centralised registry of all major prompt templates used across the marketing
platform.  Each entry carries:
  - id:          unique string identifier
  - version:     semver string
  - template:    the prompt text with {named_placeholders}
  - temperature: recommended temperature for this prompt type

Usage::

    from app.prompts.registry import get_prompt, log_prompt_usage

    p = get_prompt('sampling_system_v3')
    prompt_text = p['template'].format(...)
    version = log_prompt_usage('sampling_system_v3', variables={...})

NOTE: Services are NOT yet migrated to use this registry — they still embed
their own prompts.  This module exists so that migration can happen
incrementally, and to provide a single source-of-truth inventory.
"""
