"""
Unified Sentiment Lexicon — single source of truth for sentiment word lists.

Merges word lists previously duplicated across:
  - app/intelligence/services.py  (14 positive, 15 negative)
  - app/framing/computation.py    (~40 positive, ~30 negative)
  - app/competitor/services.py    (~10 each)

Usage:
    from app.shared.sentiment import POSITIVE_WORDS, NEGATIVE_WORDS, HEDGING_WORDS
"""

# ── POSITIVE WORDS ──────────────────────────────────────────────────────────
# Union of all three modules. The framing/computation.py set is the base;
# words from intelligence/services.py and competitor/services.py are merged in.

POSITIVE_WORDS = {
    # Recommendation strength
    'recommend', 'recommended', 'recommends', 'best', 'top', 'leading',
    'preferred', 'standout', 'excellent', 'superior', 'outstanding',
    # Trust / authority
    'trusted', 'reliable', 'proven', 'established', 'reputable', 'certified',
    'validated', 'accredited', 'endorsed',
    # Performance / quality
    'innovative', 'effective', 'efficient', 'accurate', 'powerful',
    'advanced', 'comprehensive', 'robust', 'seamless', 'impressive',
    # Market position
    'popular', 'notable', 'prominent', 'recognized', 'award-winning',
    'industry-leading', 'market-leader', 'pioneer', 'frontrunner',
    # Specific praise
    'affordable', 'user-friendly', 'intuitive', 'scalable',
    'well-designed', 'well-regarded', 'highly-rated',
    # From intelligence/services.py (already covered above, but explicit for completeness)
    'great',
}


# ── NEGATIVE WORDS ──────────────────────────────────────────────────────────
# Union of all three modules.

NEGATIVE_WORDS = {
    # Risk / concern
    'concern', 'risk', 'risky', 'warning', 'caution', 'caveat',
    'drawback', 'downside', 'limitation', 'shortcoming',
    # Quality issues
    'poor', 'weak', 'limited', 'lacking', 'insufficient', 'inadequate',
    'unreliable', 'inconsistent', 'outdated', 'slow', 'buggy',
    # Negative comparison
    'expensive', 'costly', 'overpriced', 'complex', 'complicated',
    'difficult', 'cumbersome', 'clunky',
    # Failure / absence
    'fails', 'failure', 'missing', 'absent', 'lacks', 'lack',
    'unproven', 'untested', 'questionable',
    # From competitor/services.py
    'bad', 'worst', 'avoid', 'issues', 'problems', 'concerns',
    'risks', 'inferior',
    # NOTE: Pure hedging/discourse connectives (however, although, despite,
    # nevertheless, but, yet, whereas, on the other hand) have been removed.
    # They live only in HEDGING_WORDS and are counted at reduced weight (0.3)
    # in the computation engine to prevent inflating negative sentiment.
}


# ── HEDGING WORDS ───────────────────────────────────────────────────────────
# Words that signal uncertainty rather than outright negativity.
# These often warrant a reduced weight (e.g. 0.5x) when scoring sentiment.

HEDGING_WORDS = {
    'however', 'although', 'despite', 'nevertheless', 'but', 'yet',
    'whereas', 'on the other hand', 'nonetheless', 'still', 'even so',
    'that said', 'admittedly', 'while', 'though', 'granted',
}
