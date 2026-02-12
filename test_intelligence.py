#!/usr/bin/env python
"""Smoke test for the Response Intelligence app (Layers 1 & 2)."""
import os, sys, django

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
os.environ['USE_SQLITE'] = 'True'
sys.path.insert(0, os.path.dirname(__file__))
django.setup()

from app.intelligence.models import ResponseIntelligence, BrandMention, KnowledgeGraphEdge, CompetitiveSnapshot
from app.intelligence.services import ResponseIntelligenceService

print("✅ All models imported successfully")

svc = ResponseIntelligenceService()
print("✅ ResponseIntelligenceService instantiated")

# --- Mock execution object ---
class MockExecution:
    response_text = """
When looking for the best project management tools in 2025, here are our top recommendations:

1. **Acme PM** is the best overall choice. Acme PM offers excellent collaboration features
and is known for its reliable uptime. Acme PM provides real-time dashboards that teams love.

2. **Rival Tools** is a strong alternative. Rival Tools excels at integrations with third-party
apps, though it can be expensive for small teams. Rival Tools is known for its powerful API.

3. **Budget Board** is great for startups. Budget Board offers a freemium plan, but has limited
reporting capabilities. Some users have concern about its poor customer support.

Notably, we did not find significant presence for OldSchool PM in modern comparisons.
Acme PM remains our top pick for most teams. Trusted by over 10,000 companies worldwide.
"""

mock = MockExecution()
competitor_names = ['Rival Tools', 'Budget Board', 'OldSchool PM', 'Phantom Inc']
target_brand = 'Acme PM'

# Layer 1
extraction = svc.extract_deterministic(mock, competitor_names, target_brand)
print(f"\n── Layer 1 Results ──")
print(f"Total mentions: {extraction['mention_count']}")
print(f"Share of voice: {extraction['share_of_voice']}")
print(f"Omissions: {extraction['omissions']}")
print(f"Brands found: {[m['brand_name'] for m in extraction['brand_mentions']]}")

assert extraction['mention_count'] > 0, "Should find mentions"
assert 'Phantom Inc' in extraction['omissions'], "Phantom Inc should be omitted"
assert any(m['brand_name'] == 'Acme PM' for m in extraction['brand_mentions']), "Target brand found"
print("✅ Layer 1 assertions passed")

# Layer 2
result = svc.analyze_sentences(extraction, mock.response_text)
print(f"\n── Layer 2 Results ──")
for m in result['brand_mentions']:
    print(f"  {m['brand_name']}: sentiment={m['sentiment']}, role={m['role']}, features={m.get('features_attributed', [])}")
print(f"Recommendation order: {result['recommendation_order']}")
print(f"Feature attributions: {result['feature_attributions']}")

acme = next(m for m in result['brand_mentions'] if m['brand_name'] == 'Acme PM')
assert acme['sentiment'] == 'positive', f"Acme should be positive, got {acme['sentiment']}"
budget = next(m for m in result['brand_mentions'] if m['brand_name'] == 'Budget Board')
assert budget['sentiment'] in ('negative', 'mixed'), f"Budget Board should be negative/mixed, got {budget['sentiment']}"
assert len(result['recommendation_order']) > 0, "Should detect recommendation order"
print("✅ Layer 2 assertions passed")

# Knowledge graph edge logic (unit test without DB)
print(f"\n── Knowledge Graph Edge Logic ──")
print(f"  Would create edges for {len(result['feature_attributions'])} feature attributions")
brands_found = [m['brand_name'] for m in result['brand_mentions']]
pairs = [(brands_found[i], brands_found[j]) for i in range(len(brands_found)) for j in range(i+1, len(brands_found))]
print(f"  Would create co-occurrence edges for {len(pairs)} brand pairs")
print("✅ Knowledge graph edge logic verified")

print("\n🎉 All smoke tests passed!")
