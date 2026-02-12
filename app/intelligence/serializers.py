from rest_framework import serializers
from .models import ResponseIntelligence, BrandMention, KnowledgeGraphEdge, CompetitiveSnapshot, CitationExtract


class BrandMentionSerializer(serializers.ModelSerializer):
    class Meta:
        model = BrandMention
        fields = [
            'id', 'brand_name', 'brand', 'mention_count',
            'first_position', 'first_paragraph', 'contexts',
            'sentiment', 'sentiment_scores', 'role',
            'features_attributed', 'is_target_brand', 'is_known_competitor',
        ]


class CitationExtractSerializer(serializers.ModelSerializer):
    class Meta:
        model = CitationExtract
        fields = [
            'id', 'url', 'domain', 'anchor_text', 'context_sentence',
            'cited_brand', 'citation_type', 'position_in_response', 'created_at',
        ]


class ResponseIntelligenceSerializer(serializers.ModelSerializer):
    mentions = BrandMentionSerializer(many=True, read_only=True)
    citations = CitationExtractSerializer(many=True, read_only=True)
    execution_id = serializers.PrimaryKeyRelatedField(
        source='sampling_execution', read_only=True
    )

    class Meta:
        model = ResponseIntelligence
        fields = [
            'id', 'execution_id', 'brand_mentions', 'share_of_voice',
            'recommendation_order', 'omissions', 'feature_attributions',
            'mention_count', 'processed_at', 'layer_versions', 'metadata',
            'mentions', 'citations',
        ]


class KnowledgeGraphEdgeSerializer(serializers.ModelSerializer):
    class Meta:
        model = KnowledgeGraphEdge
        fields = [
            'id', 'source_type', 'source_name', 'relationship',
            'target_type', 'target_name', 'weight',
            'first_seen', 'last_seen', 'observation_count',
            'sampling_run', 'metadata',
        ]


class CompetitiveSnapshotSerializer(serializers.ModelSerializer):
    brand_name = serializers.CharField(source='brand.name', read_only=True)

    class Meta:
        model = CompetitiveSnapshot
        fields = [
            'id', 'sampling_run', 'brand', 'brand_name',
            'summary', 'narrative_themes', 'competitive_position',
            'share_of_voice_avg', 'top_competitors',
            'created_at', 'layer3_processed',
        ]
