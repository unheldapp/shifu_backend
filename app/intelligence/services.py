import logging
import re
from collections import defaultdict
from django.db.models import F
from django.utils import timezone

from urllib.parse import urlparse

from app.shared.sentiment import POSITIVE_WORDS as _SHARED_POSITIVE, NEGATIVE_WORDS as _SHARED_NEGATIVE
from .models import ResponseIntelligence, BrandMention, KnowledgeGraphEdge, CompetitiveSnapshot, CitationExtract

logger = logging.getLogger(__name__)


class ResponseIntelligenceService:
    """Layers 1 & 2 of the Response Intelligence pipeline."""

    POSITIVE_WORDS = _SHARED_POSITIVE
    NEGATIVE_WORDS = _SHARED_NEGATIVE

    FEATURE_PATTERNS = [
        r'{brand}\s+is\s+known\s+for\s+(.+?)(?:\.|,|;|$)',
        r'{brand}\s+offers\s+(.+?)(?:\.|,|;|$)',
        r'{brand}\s+provides\s+(.+?)(?:\.|,|;|$)',
        r'{brand}\s+excels\s+at\s+(.+?)(?:\.|,|;|$)',
        r"{brand}'s\s+(.+?)(?:\s+is|\s+are|\.|,|;|$)",
        r'key\s+feature\s+of\s+{brand}\s+is\s+(.+?)(?:\.|,|;|$)',
    ]

    # ── Layer 1: Deterministic extraction ────────────────────────────────

    def extract_deterministic(self, execution, competitor_names, target_brand_name, brand_aliases=None):
        """Layer 1: regex/string-based brand mention extraction."""
        brand_aliases = brand_aliases or []
        response_text = execution.response_text or ''
        if not response_text:
            return self._empty_extraction(competitor_names, target_brand_name)

        # Build lookup: all names we care about
        all_names = {}  # canonical_lower -> canonical
        for name in [target_brand_name] + list(brand_aliases) + list(competitor_names):
            if name:
                all_names[name.lower()] = name

        # Deduplicate aliases → target brand canonical
        canonical_map = {}  # lower_name -> canonical_brand_name
        for alias in [target_brand_name] + list(brand_aliases):
            if alias:
                canonical_map[alias.lower()] = target_brand_name
        for comp in competitor_names:
            if comp:
                canonical_map.setdefault(comp.lower(), comp)

        # Fuzzy match: find approximate spellings of the target brand in the response
        # This catches common AI misspellings (e.g. "Akshaykalpa" vs "Akshayakalpa")
        fuzzy_matches = self._find_fuzzy_brand_matches(
            response_text, target_brand_name, brand_aliases or [],
        )
        for fm in fuzzy_matches:
            canonical_map.setdefault(fm.lower(), target_brand_name)

        paragraphs = response_text.split('\n')
        sentences = re.split(r'(?<=[.!?])\s+', response_text)

        brand_data = defaultdict(lambda: {
            'mention_count': 0,
            'first_position': None,
            'first_paragraph': None,
            'contexts': [],
            'positions': [],
        })

        # Find mentions
        for name_lower, canonical in canonical_map.items():
            pattern = re.compile(r'\b' + re.escape(name_lower) + r'\b', re.IGNORECASE)
            for match in pattern.finditer(response_text):
                bd = brand_data[canonical]
                bd['mention_count'] += 1
                bd['positions'].append(match.start())
                if bd['first_position'] is None or match.start() < bd['first_position']:
                    bd['first_position'] = match.start()

            # Paragraph number
            if brand_data[canonical]['first_position'] is not None and brand_data[canonical]['first_paragraph'] is None:
                offset = 0
                for i, para in enumerate(paragraphs):
                    if brand_data[canonical]['first_position'] < offset + len(para) + 1:
                        brand_data[canonical]['first_paragraph'] = i + 1
                        break
                    offset += len(para) + 1

            # Sentence contexts
            for sent in sentences:
                if re.search(r'\b' + re.escape(name_lower) + r'\b', sent, re.IGNORECASE):
                    ctx = sent.strip()
                    if ctx and ctx not in brand_data[canonical]['contexts']:
                        brand_data[canonical]['contexts'].append(ctx)

        # Share of voice (by mention count proportion)
        total_mentions = sum(d['mention_count'] for d in brand_data.values())
        share_of_voice = {}
        for brand_name, data in brand_data.items():
            share_of_voice[brand_name] = round(
                (data['mention_count'] / total_mentions * 100) if total_mentions > 0 else 0, 2
            )

        # Omissions
        found_lower = {k for k, v in canonical_map.items() if brand_data[v]['mention_count'] > 0}
        omissions = [
            comp for comp in competitor_names
            if comp.lower() not in found_lower
        ]

        # Build brand_mentions list
        brand_mentions = []
        for brand_name, data in brand_data.items():
            if data['mention_count'] == 0:
                continue
            brand_mentions.append({
                'brand_name': brand_name,
                'mention_count': data['mention_count'],
                'first_position': data['first_position'],
                'first_paragraph': data['first_paragraph'] or 1,
                'contexts': data['contexts'],
                'is_target_brand': brand_name == target_brand_name,
                'is_known_competitor': brand_name in competitor_names,
            })

        return {
            'brand_mentions': brand_mentions,
            'share_of_voice': share_of_voice,
            'omissions': omissions,
            'mention_count': total_mentions,
            'recommendation_order': [],
            'feature_attributions': [],
            'sentences': sentences,
        }

    def _find_fuzzy_brand_matches(self, text, brand_name, existing_aliases):
        """Find approximate matches of the brand name in response text.

        Catches common AI spelling variants (vowel insertions/deletions,
        transpositions) by scanning unique tokens in the text for words
        within edit distance 2 of the brand name or its aliases.
        """
        if len(brand_name) < 4:
            return []

        known_lower = {brand_name.lower()} | {a.lower() for a in existing_aliases}
        min_len = max(3, len(brand_name) - 3)
        max_len = len(brand_name) + 3

        # Extract unique alpha tokens of similar length to brand name
        words = set(re.findall(
            r'\b[a-zA-Z]{' + str(min_len) + ',' + str(max_len) + r'}\b', text
        ))

        matches = []
        max_dist = 2 if len(brand_name) >= 6 else 1
        for word in words:
            word_lower = word.lower()
            if word_lower in known_lower:
                continue
            dist = self._edit_distance(brand_name.lower(), word_lower)
            if dist <= max_dist:
                matches.append(word)
                logger.info("Fuzzy brand match: '%s' ≈ '%s' (edit distance %d)", word, brand_name, dist)

        return matches

    @staticmethod
    def _edit_distance(s1, s2):
        """Levenshtein edit distance between two strings."""
        if len(s1) < len(s2):
            return ResponseIntelligenceService._edit_distance(s2, s1)
        if len(s2) == 0:
            return len(s1)
        prev_row = list(range(len(s2) + 1))
        for i, c1 in enumerate(s1):
            curr_row = [i + 1]
            for j, c2 in enumerate(s2):
                curr_row.append(min(
                    prev_row[j + 1] + 1,    # insertion
                    curr_row[j] + 1,         # deletion
                    prev_row[j] + (c1 != c2) # substitution
                ))
            prev_row = curr_row
        return prev_row[-1]

    def _empty_extraction(self, competitor_names, target_brand_name):
        return {
            'brand_mentions': [],
            'share_of_voice': {},
            'omissions': list(competitor_names),
            'mention_count': 0,
            'recommendation_order': [],
            'feature_attributions': [],
            'sentences': [],
        }

    # ── Layer 1b: Citation extraction ───────────────────────────────────

    KNOWN_SOURCES = {
        'WHO': 'World Health Organization', 'FDA': 'FDA', 'CDC': 'CDC',
        'EPA': 'EPA', 'NIH': 'NIH', 'Reuters': 'Reuters', 'AP News': 'AP News',
        'Bloomberg': 'Bloomberg', 'Forbes': 'Forbes', 'Mayo Clinic': 'Mayo Clinic',
        'WebMD': 'WebMD', 'Gartner': 'Gartner', 'McKinsey': 'McKinsey',
        'Forrester': 'Forrester', 'Statista': 'Statista',
    }

    STUDY_PATTERNS = [
        r'(?:published in|according to a study in|a \d{4} study (?:by|in|from))\s+([^,.\n]+)',
        r'(?:research (?:by|from|published in))\s+([^,.\n]+)',
        r'(?:journal of|The Lancet|Nature|BMJ|JAMA|Science)\b',
    ]

    def extract_citations(self, response_text, brand_domain_map=None):
        """Extract citations, URLs, source references from response text."""
        if not response_text:
            return []

        brand_domain_map = brand_domain_map or {}
        citations = []
        sentences = re.split(r'(?<=[.!?])\s+', response_text)

        def _get_sentence_for_pos(pos):
            offset = 0
            for s in sentences:
                if offset <= pos < offset + len(s) + 1:
                    return s.strip()
                offset += len(s) + 1
            return ''

        def _domain_to_brand(domain):
            d = domain.lower().replace('www.', '')
            for dom, brand in brand_domain_map.items():
                if d == dom.lower().replace('www.', '') or d.endswith('.' + dom.lower().replace('www.', '')):
                    return brand
            return ''

        seen = set()

        # 1. Markdown links [text](url)
        for m in re.finditer(r'\[([^\]]+)\]\((https?://[^\s\)]+)\)', response_text):
            anchor, url = m.group(1), m.group(2)
            domain = urlparse(url).netloc.lower()
            key = ('url', url, m.start())
            if key not in seen:
                seen.add(key)
                citations.append({
                    'url': url, 'domain': domain, 'anchor_text': anchor,
                    'context_sentence': _get_sentence_for_pos(m.start()),
                    'cited_brand': _domain_to_brand(domain),
                    'citation_type': 'direct_link', 'position_in_response': m.start(),
                })

        # 2. Full URLs (not already captured by markdown)
        for m in re.finditer(r'https?://[^\s\)\]<>"]+', response_text):
            url = m.group(0).rstrip('.,;:')
            if ('url', url, m.start()) in seen:
                continue
            domain = urlparse(url).netloc.lower()
            ctx = _get_sentence_for_pos(m.start())
            seen.add(('url', url, m.start()))
            citations.append({
                'url': url, 'domain': domain,
                'anchor_text': url[:500],
                'context_sentence': ctx,
                'cited_brand': _domain_to_brand(domain),
                'citation_type': 'direct_link', 'position_in_response': m.start(),
            })

        # 3. Bare domains (e.g. "philips.com")
        for m in re.finditer(r'\b([a-zA-Z0-9-]+\.(?:com|org|net|edu|gov|io|co|uk|de|fr|in))\b', response_text):
            domain = m.group(1).lower()
            if any(c['domain'].endswith(domain) for c in citations if c['position_in_response'] == m.start()):
                continue
            key = ('domain', domain, m.start())
            if key in seen:
                continue
            seen.add(key)
            citations.append({
                'url': f'https://{domain}', 'domain': domain,
                'anchor_text': domain,
                'context_sentence': _get_sentence_for_pos(m.start()),
                'cited_brand': _domain_to_brand(domain),
                'citation_type': 'reference', 'position_in_response': m.start(),
            })

        # 4. Known source mentions ("according to WHO", "FDA-approved")
        for source_name in self.KNOWN_SOURCES:
            for m in re.finditer(r'\b' + re.escape(source_name) + r'\b', response_text, re.IGNORECASE):
                key = ('source', source_name.lower(), m.start())
                if key in seen:
                    continue
                seen.add(key)
                citations.append({
                    'url': '', 'domain': source_name.lower().replace(' ', ''),
                    'anchor_text': source_name,
                    'context_sentence': _get_sentence_for_pos(m.start()),
                    'cited_brand': '',
                    'citation_type': 'source_mention', 'position_in_response': m.start(),
                })

        # 5. Academic / study citations
        for pat in self.STUDY_PATTERNS:
            for m in re.finditer(pat, response_text, re.IGNORECASE):
                key = ('study', m.group(0).lower().strip()[:80], m.start())
                if key in seen:
                    continue
                seen.add(key)
                citations.append({
                    'url': '', 'domain': '',
                    'anchor_text': m.group(0).strip()[:500],
                    'context_sentence': _get_sentence_for_pos(m.start()),
                    'cited_brand': '',
                    'citation_type': 'study_citation', 'position_in_response': m.start(),
                })

        citations.sort(key=lambda c: c['position_in_response'])
        return citations

    # ── Layer 2: Sentence-level analysis ─────────────────────────────────

    def analyze_sentences(self, extraction_result, response_text, sentences=None):
        """Layer 2: rule-based sentiment, feature attribution, recommendation order."""
        if not response_text:
            return extraction_result

        if sentences is None:
            sentences = re.split(r'(?<=[.!?])\s+', response_text)
        sentences_lower = [s.lower() for s in sentences]

        # Sentiment per brand mention
        for mention in extraction_result['brand_mentions']:
            pos_count = 0
            neg_count = 0
            for ctx in mention.get('contexts', []):
                ctx_lower = ctx.lower()
                pos_count += sum(1 for w in self.POSITIVE_WORDS if re.search(r'\b' + re.escape(w) + r'\b', ctx_lower))
                neg_count += sum(1 for w in self.NEGATIVE_WORDS if re.search(r'\b' + re.escape(w) + r'\b', ctx_lower))

            total = pos_count + neg_count
            if total == 0:
                sentiment = 'neutral'
                scores = {'positive': 0.0, 'negative': 0.0, 'neutral': 1.0}
            elif pos_count > 0 and neg_count > 0:
                sentiment = 'mixed'
                scores = {
                    'positive': round(pos_count / total, 2),
                    'negative': round(neg_count / total, 2),
                    'neutral': 0.0,
                }
            elif pos_count > neg_count:
                sentiment = 'positive'
                scores = {'positive': round(pos_count / total, 2), 'negative': round(neg_count / total, 2), 'neutral': 0.0}
            else:
                sentiment = 'negative'
                scores = {'positive': round(pos_count / total, 2), 'negative': round(neg_count / total, 2), 'neutral': 0.0}

            mention['sentiment'] = sentiment
            mention['sentiment_scores'] = scores

        # Feature attribution
        feature_attributions = []
        for mention in extraction_result['brand_mentions']:
            brand_name = mention['brand_name']
            features = []
            for pat_template in self.FEATURE_PATTERNS:
                pat = pat_template.format(brand=re.escape(brand_name))
                for ctx in mention.get('contexts', []):
                    m = re.search(pat, ctx, re.IGNORECASE)
                    if m:
                        feat = m.group(1).strip()[:100]
                        if feat and feat not in features:
                            features.append(feat)
                            feature_attributions.append({
                                'brand': brand_name,
                                'feature': feat,
                                'sentiment': mention.get('sentiment', 'neutral'),
                            })
            mention['features_attributed'] = features

        extraction_result['feature_attributions'] = feature_attributions

        # Recommendation order
        rec_order = self._parse_recommendation_order(response_text, extraction_result['brand_mentions'])
        extraction_result['recommendation_order'] = rec_order

        # Assign roles
        rec_set = set(rec_order[:3])
        mentioned_names = {m['brand_name'] for m in extraction_result['brand_mentions']}
        for mention in extraction_result['brand_mentions']:
            name = mention['brand_name']
            if mention.get('sentiment') == 'negative':
                mention['role'] = 'warned_against'
            elif name in rec_set:
                mention['role'] = 'recommended'
            elif len(mentioned_names) > 1:
                mention['role'] = 'compared'
            else:
                mention['role'] = 'listed'

        return extraction_result

    def _parse_recommendation_order(self, text, brand_mentions):
        """Parse recommendation order from numbered lists, headings, superlatives."""
        order = []
        brand_names = [m['brand_name'] for m in brand_mentions]

        # Numbered list: "1. BrandName" or "1) BrandName"
        numbered = re.findall(r'(?:^|\n)\s*\d+[\.\)]\s*\*{0,2}([^\n*]+)', text)
        for item in numbered:
            for bn in brand_names:
                if bn.lower() in item.lower() and bn not in order:
                    order.append(bn)

        # Superlatives / recommendation phrases — first match gets top position
        rec_phrases = [
            r'(?:best overall|top pick|first choice|most recommended|our pick)[:\s]*([^\n.]+)',
            r'(?:we recommend|i recommend|recommended)[:\s]*([^\n.]+)',
        ]
        top_pick_found = False
        for pat in rec_phrases:
            m = re.search(pat, text, re.IGNORECASE)
            if m:
                fragment = m.group(1)
                for bn in brand_names:
                    if bn.lower() in fragment.lower() and bn not in order:
                        if not top_pick_found:
                            order.insert(0, bn)
                            top_pick_found = True
                        else:
                            # Subsequent recommendation phrases go after the top pick
                            order.append(bn)

        # Heading order as fallback
        headings = re.findall(r'(?:^|\n)#{1,3}\s+(.+)', text)
        for heading in headings:
            for bn in brand_names:
                if bn.lower() in heading.lower() and bn not in order:
                    order.append(bn)

        return order

    # ── Orchestration ────────────────────────────────────────────────────

    def process_execution(self, execution, brand, decision_space, brand_lookup=None):
        """Run Layer 1 → Layer 2 → save. Idempotent."""
        if ResponseIntelligence.objects.filter(sampling_execution=execution).exists():
            return ResponseIntelligence.objects.get(sampling_execution=execution)

        competitor_names = list(
            decision_space.competitors.values_list('name', flat=True)
        )
        target_brand_name = brand.name
        brand_aliases = brand.brand_aliases or []

        # Layer 1
        extraction = self.extract_deterministic(execution, competitor_names, target_brand_name, brand_aliases)
        # Layer 2 - reuse pre-split sentences from Layer 1
        sentences = extraction.pop('sentences', None)
        result = self.analyze_sentences(extraction, execution.response_text or '', sentences=sentences)

        # Save ResponseIntelligence
        ri = ResponseIntelligence.objects.create(
            sampling_execution=execution,
            brand_mentions=result['brand_mentions'],
            share_of_voice=result['share_of_voice'],
            recommendation_order=result['recommendation_order'],
            omissions=result['omissions'],
            feature_attributions=result['feature_attributions'],
            mention_count=result['mention_count'],
            layer_versions={'layer1': '1.0', 'layer2': '1.0'},
        )

        # Save BrandMention records
        from app.brand.models import Brand
        if brand_lookup is None:
            brand_lookup = {b.name.lower(): b for b in Brand.objects.all()}
        for m in result['brand_mentions']:
            linked_brand = None
            if m.get('is_target_brand'):
                linked_brand = brand
            else:
                linked_brand = brand_lookup.get(m['brand_name'].lower())

            BrandMention.objects.create(
                response_intelligence=ri,
                brand_name=m['brand_name'],
                brand=linked_brand,
                mention_count=m['mention_count'],
                first_position=m.get('first_position', 0) or 0,
                first_paragraph=m.get('first_paragraph', 1) or 1,
                contexts=m.get('contexts', []),
                sentiment=m.get('sentiment', 'neutral'),
                sentiment_scores=m.get('sentiment_scores', {}),
                role=m.get('role', 'listed'),
                features_attributed=m.get('features_attributed', []),
                is_target_brand=m.get('is_target_brand', False),
                is_known_competitor=m.get('is_known_competitor', False),
            )

        # Extract and save citations
        brand_domain_map = {}
        if hasattr(brand, 'website') and brand.website:
            domain = urlparse(brand.website).netloc or brand.website
            brand_domain_map[domain] = brand.name
        for comp in decision_space.competitors.all():
            if hasattr(comp, 'website') and comp.website:
                d = urlparse(comp.website).netloc or comp.website
                brand_domain_map[d] = comp.name

        citation_dicts = self.extract_citations(execution.response_text or '', brand_domain_map)
        for cd in citation_dicts:
            CitationExtract.objects.create(
                response_intelligence=ri,
                url=cd['url'],
                domain=cd['domain'],
                anchor_text=cd['anchor_text'][:500],
                context_sentence=cd['context_sentence'],
                cited_brand=cd['cited_brand'],
                citation_type=cd['citation_type'],
                position_in_response=cd['position_in_response'],
            )

        return ri

    def process_sampling_run(self, sampling_run, brand=None):
        """Process all completed executions in a sampling run."""
        decision_space = sampling_run.decision_space
        if brand is None:
            brand = decision_space.brand

        executions = sampling_run.executions.filter(status='completed')
        total = executions.count()
        logger.info("Processing %d executions for %s...", total, brand.name)

        from app.brand.models import Brand
        all_brands = {b.name.lower(): b for b in Brand.objects.all()}

        intelligence_list = []
        for i, execution in enumerate(executions, 1):
            ri = self.process_execution(execution, brand, decision_space, brand_lookup=all_brands)
            intelligence_list.append(ri)
            if i % 10 == 0 or i == total:
                logger.debug("  [%d/%d] processed", i, total)

        # Build knowledge graph edges
        for ri in intelligence_list:
            self.build_knowledge_graph_edges(ri, sampling_run)

        # Build competitive snapshot
        self._build_snapshot(sampling_run, brand, intelligence_list)
        logger.info("Done. %d executions processed.", len(intelligence_list))
        return intelligence_list

    def build_knowledge_graph_edges(self, response_intelligence, sampling_run):
        """Create/update KnowledgeGraphEdge records from a ResponseIntelligence."""
        now = timezone.now()
        mentions = response_intelligence.brand_mentions or []
        feature_attrs = response_intelligence.feature_attributions or []
        mentioned_brands = [m['brand_name'] for m in mentions if m.get('mention_count', 0) > 0]

        # Feature edges
        for fa in feature_attrs:
            self._upsert_edge(
                'brand', fa['brand'], 'has_feature', 'feature', fa['feature'],
                sampling_run, now,
            )

        # Co-occurrence & comparison edges
        for i, b1 in enumerate(mentioned_brands):
            for b2 in mentioned_brands[i + 1:]:
                # Check if they share a sentence context
                b1_contexts = set()
                b2_contexts = set()
                for m in mentions:
                    if m['brand_name'] == b1:
                        b1_contexts = set(m.get('contexts', []))
                    if m['brand_name'] == b2:
                        b2_contexts = set(m.get('contexts', []))
                shared = b1_contexts & b2_contexts
                if shared:
                    self._upsert_edge('brand', b1, 'compared_with', 'brand', b2, sampling_run, now)
                else:
                    self._upsert_edge('brand', b1, 'mentioned_alongside', 'brand', b2, sampling_run, now)

        # Citation edges
        for citation in response_intelligence.citations.all():
            if citation.cited_brand and citation.domain:
                self._upsert_edge('brand', citation.cited_brand, 'cited_by', 'domain', citation.domain, sampling_run, now)
            if citation.citation_type in ('study_citation', 'source_mention') and citation.anchor_text:
                # Link sources to brands mentioned in same sentence
                for m in mentions:
                    if m['brand_name'].lower() in citation.context_sentence.lower():
                        self._upsert_edge('brand', m['brand_name'], 'supported_by', 'source', citation.anchor_text[:100], sampling_run, now)
            if citation.domain:
                # Link citation domain to decision dimensions via the execution's prompt
                try:
                    dims = response_intelligence.sampling_execution.prompt_variant.prompt.dimension
                    if dims:
                        dim_name = dims.name if hasattr(dims, 'name') else str(dims)
                        self._upsert_edge('domain', citation.domain, 'cited_in_context_of', 'dimension', dim_name, sampling_run, now)
                except Exception:
                    pass

        # Recommendation edges
        rec_order = response_intelligence.recommendation_order or []
        for brand_name in rec_order:
            self._upsert_edge('brand', brand_name, 'recommended_for', 'context', 'response', sampling_run, now)

    def _upsert_edge(self, src_type, src_name, rel, tgt_type, tgt_name, sampling_run, now):
        edge, created = KnowledgeGraphEdge.objects.get_or_create(
            source_type=src_type,
            source_name=src_name,
            relationship=rel,
            target_type=tgt_type,
            target_name=tgt_name,
            defaults={
                'weight': 1.0,
                'first_seen': now,
                'last_seen': now,
                'observation_count': 1,
                'sampling_run': sampling_run,
            },
        )
        if not created:
            KnowledgeGraphEdge.objects.filter(pk=edge.pk).update(
                weight=F('weight') + 1.0,
                observation_count=F('observation_count') + 1,
                last_seen=now,
                sampling_run=sampling_run,
            )

    def _build_snapshot(self, sampling_run, brand, intelligence_list):
        """Build or update CompetitiveSnapshot from processed intelligence."""
        if not intelligence_list:
            return

        # Aggregate share of voice
        sov_totals = defaultdict(list)
        all_mentions = defaultdict(int)
        for ri in intelligence_list:
            for bname, pct in (ri.share_of_voice or {}).items():
                sov_totals[bname].append(pct)
            for m in (ri.brand_mentions or []):
                all_mentions[m['brand_name']] += m.get('mention_count', 0)

        sov_avg = {k: round(sum(v) / len(v), 2) for k, v in sov_totals.items()}
        top_competitors = sorted(
            [(k, v) for k, v in all_mentions.items() if k != brand.name],
            key=lambda x: -x[1],
        )
        top_competitors_list = [{'name': k, 'total_mentions': v} for k, v in top_competitors[:10]]

        summary = {
            'total_executions': len(intelligence_list),
            'total_mentions': sum(all_mentions.values()),
            'brands_found': list(all_mentions.keys()),
        }

        CompetitiveSnapshot.objects.update_or_create(
            sampling_run=sampling_run,
            defaults={
                'brand': brand,
                'summary': summary,
                'share_of_voice_avg': sov_avg,
                'top_competitors': top_competitors_list,
                'created_at': timezone.now(),
            },
        )
