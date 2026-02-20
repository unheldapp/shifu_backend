#!/usr/bin/env python
"""Seed skincare brand registry using GPT-4o."""
import os, sys, json, time, re

os.environ['DJANGO_SETTINGS_MODULE'] = 'config.settings'
import django; django.setup()
from django.conf import settings
from openai import OpenAI

client = OpenAI(api_key=settings.OPENAI_API_KEY)

SUBCATEGORIES = [
    "Face Wash",
    "Moisturizer (face)",
    "Sunscreen",
    "Serum",
    "Acne Treatment",
    "Anti-Aging",
    "Dark Spot / Pigmentation Treatment",
    "Body Lotion / Body Cream",
    "Lip Care / Lip Balm",
    "Makeup Remover / Cleansing",
]

PROMPT_TEMPLATE = """List every brand that sells {subcategory} products in India as of 2025. Be exhaustive. Include:
- Major international brands (L'Oreal, Neutrogena, etc.)
- Indian D2C/startup brands (Mamaearth, Plum, Dot & Key, etc.)
- Ayurvedic/herbal brands (Himalaya, Biotique, Patanjali, etc.)
- Pharmacy/dermat brands (Cipla, Fixderma, etc.)
- Korean/Japanese beauty brands available in India
- Premium/luxury brands available in India
- Budget/mass market brands
- Any niche or emerging brands

For each brand, provide:
- brand_name: The canonical name
- aliases: Common variations, abbreviations, misspellings people use
- parent_company: Parent/holding company if known

Return as JSON object with key "brands" containing an array of objects. Be comprehensive — missing a brand is worse than including an obscure one.
Do NOT include generic ingredients (retinol, niacinamide, etc.) or product types (face wash, cream) as brands."""

# Blocklist for filtering
INGREDIENTS = {
    'retinol', 'niacinamide', 'vitamin c', 'vitamin e', 'hyaluronic acid',
    'salicylic acid', 'glycolic acid', 'lactic acid', 'benzoyl peroxide',
    'alpha arbutin', 'kojic acid', 'azelaic acid', 'ceramide', 'peptide',
    'collagen', 'squalane', 'zinc oxide', 'titanium dioxide', 'aha', 'bha',
    'pha', 'retinal', 'bakuchiol', 'tranexamic acid', 'ferulic acid',
    'ascorbic acid', 'tocopherol', 'allantoin', 'centella', 'cica',
    'snail mucin', 'tea tree', 'aloe vera', 'turmeric', 'charcoal',
}
PRODUCT_TYPES = {
    'face wash', 'moisturizer', 'sunscreen', 'serum', 'cream', 'lotion',
    'cleanser', 'toner', 'mask', 'scrub', 'gel', 'oil', 'balm', 'mist',
    'lip balm', 'body lotion', 'face cream', 'night cream', 'day cream',
    'eye cream', 'sheet mask', 'peel', 'exfoliator', 'makeup remover',
    'micellar water', 'cleansing oil', 'cleansing balm', 'face pack',
    'body cream', 'hand cream', 'foot cream', 'lip care',
}
GENERIC_TERMS = {
    'natural', 'organic', 'herbal', 'ayurvedic', 'derma', 'skin',
    'beauty', 'care', 'glow', 'fresh', 'pure', 'clear', 'bright',
    'white', 'fair', 'anti aging', 'anti-aging', 'spf',
}

def is_garbage(name):
    low = name.strip().lower()
    if len(low) < 2:
        return True
    if low in INGREDIENTS or low in PRODUCT_TYPES or low in GENERIC_TERMS:
        return True
    return False

# Load existing registry
REG_PATH = 'app/shared/data/categories/skincare_india.json'
with open(REG_PATH) as f:
    registry = json.load(f)

existing_brands = registry.get('brands', {})
before_count = len(existing_brands)
print(f"Existing brands: {before_count}")

# Build lookup (lowercase brand name -> actual key)
brand_lookup = {k.lower(): k for k in existing_brands}

# Collect all LLM brands
all_llm_brands = []
total_input_tokens = 0
total_output_tokens = 0

for i, subcat in enumerate(SUBCATEGORIES):
    print(f"\n[{i+1}/10] Fetching brands for: {subcat}")
    prompt = PROMPT_TEMPLATE.format(subcategory=subcat)
    
    resp = client.chat.completions.create(
        model="gpt-4o",
        messages=[{"role": "user", "content": prompt}],
        response_format={"type": "json_object"},
        temperature=0.3,
    )
    
    usage = resp.usage
    total_input_tokens += usage.prompt_tokens
    total_output_tokens += usage.completion_tokens
    print(f"  Tokens: {usage.prompt_tokens} in / {usage.completion_tokens} out")
    
    data = json.loads(resp.choices[0].message.content)
    brands = data.get('brands', data.get('brand_list', []))
    if isinstance(brands, dict):
        brands = list(brands.values())
    print(f"  Got {len(brands)} brands")
    
    for b in brands:
        b['_source_subcategory'] = subcat
    all_llm_brands.extend(brands)
    
    time.sleep(0.5)

# Merge
new_added = []
skipped_dup = 0
skipped_garbage = 0

for b in all_llm_brands:
    name = b.get('brand_name', '').strip()
    if not name:
        skipped_garbage += 1
        continue
    if is_garbage(name):
        skipped_garbage += 1
        continue
    
    aliases = [a.strip() for a in b.get('aliases', []) if isinstance(a, str) and a.strip()]
    parent = b.get('parent_company')
    if isinstance(parent, str):
        parent = parent.strip() or None
    
    low = name.lower()
    if low in brand_lookup:
        # Merge aliases only
        existing_key = brand_lookup[low]
        existing_aliases = set(a.lower() for a in existing_brands[existing_key].get('aliases', []))
        for alias in aliases:
            if alias.lower() not in existing_aliases:
                existing_brands[existing_key]['aliases'].append(alias)
                existing_aliases.add(alias.lower())
        skipped_dup += 1
    else:
        # Check if any alias matches existing brand
        found = False
        for alias in aliases:
            if alias.lower() in brand_lookup:
                found = True
                break
        if found:
            skipped_dup += 1
            continue
        
        existing_brands[name] = {
            'aliases': aliases,
            'parent_company': parent,
        }
        brand_lookup[low] = name
        for alias in aliases:
            brand_lookup[alias.lower()] = name
        new_added.append(name)

after_count = len(existing_brands)

print(f"\n{'='*50}")
print(f"Brands before: {before_count}")
print(f"New brands added: {len(new_added)}")
print(f"Skipped (duplicates): {skipped_dup}")
print(f"Skipped (garbage): {skipped_garbage}")
print(f"Total brands now: {after_count}")
print(f"\nSample of NEW brands (up to 20):")
for b in new_added[:20]:
    info = existing_brands[b]
    print(f"  {b} ({info.get('parent_company', 'N/A')})")

# Save
registry['brands'] = existing_brands
with open(REG_PATH, 'w') as f:
    json.dump(registry, f, indent=2, ensure_ascii=False)
print(f"\nSaved to {REG_PATH}")

# Cost estimate (GPT-4o pricing: $2.50/1M input, $10/1M output)
input_cost = total_input_tokens * 2.50 / 1_000_000
output_cost = total_output_tokens * 10.0 / 1_000_000
total_cost = input_cost + output_cost
print(f"\nCost estimate:")
print(f"  Input tokens:  {total_input_tokens:,} (${input_cost:.4f})")
print(f"  Output tokens: {total_output_tokens:,} (${output_cost:.4f})")
print(f"  Total: ${total_cost:.4f}")
