from rest_framework import serializers
from django.db import models
from .models import Brand


class BrandListSerializer(serializers.ModelSerializer):
    """Lightweight serializer for list views."""
    decision_spaces_count = serializers.IntegerField(source='decision_spaces.count', read_only=True)
    active_decision_space_id = serializers.SerializerMethodField()
    created_by_username = serializers.CharField(source='created_by.username', read_only=True)
    location = serializers.CharField(source='location_display', read_only=True)
    signals_count = serializers.SerializerMethodField()
    actions_count = serializers.SerializerMethodField()
    latest_influence_score = serializers.SerializerMethodField()
    last_run_date = serializers.SerializerMethodField()
    
    class Meta:
        model = Brand
        fields = [
            'id', 'name', 'slug', 'brand_id', 'industry',
            'company_size', 'country', 'location',
            'onboarding_status', 'enrichment_status',
            'decision_spaces_count', 'active_decision_space_id',
            'signals_count', 'actions_count', 'latest_influence_score', 'last_run_date',
            'created_by_username', 'created_at', 'updated_at'
        ]
    
    def get_active_decision_space_id(self, obj):
        active = obj.active_decision_space
        return active.id if active else None
    
    def get_signals_count(self, obj):
        """Get total signal count for this brand."""
        from app.framing.models import DecisionSignal
        return DecisionSignal.objects.filter(brand=obj).count()
    
    def get_actions_count(self, obj):
        """Get total action count for this brand."""
        from app.action.models import ActionPlan
        return ActionPlan.objects.filter(brand=obj).aggregate(
            total=models.Sum('total_actions')
        )['total'] or 0
    
    def get_latest_influence_score(self, obj):
        """Get latest influence score for this brand."""
        from app.influence.models import InfluenceScore
        latest = InfluenceScore.objects.filter(
            brand=obj,
            level='overall'
        ).order_by('-created_at').first()
        return float(latest.normalized_score) if latest else 0
    
    def get_last_run_date(self, obj):
        """Get date of last sampling run for this brand."""
        from app.sampling.models import SamplingRun
        latest_run = SamplingRun.objects.filter(
            decision_space__brand=obj
        ).order_by('-created_at').first()
        return latest_run.created_at.isoformat() if latest_run and latest_run.created_at else None


class BrandDetailSerializer(serializers.ModelSerializer):
    """Full serializer for brand details."""
    decision_spaces_count = serializers.IntegerField(source='decision_spaces.count', read_only=True)
    created_by_username = serializers.CharField(source='created_by.username', read_only=True)
    location = serializers.CharField(source='location_display', read_only=True)
    competitor_names = serializers.ListField(source='competitor_names_display', read_only=True)
    
    class Meta:
        model = Brand
        fields = [
            'id', 'name', 'slug', 'brand_id', 'brand_aliases',
            'industry', 'company_size', 'founded_year', 'pricing_tier',
            'country', 'city', 'operating_regions', 'region', 'location',
            'website', 'logo_url',
            'key_products', 'value_proposition', 'primary_audience',
            'known_competitors', 'competitor_names',
            'target_markets', 'specific_category',
            'onboarding_status', 'enrichment_status', 'enriched_at',
            'description', 'ai_enrichment',
            'metadata', 'decision_spaces_count', 'created_by_username',
            'created_at', 'updated_at'
        ]


class BrandCreateSerializer(serializers.ModelSerializer):
    """
    Serializer for creating/onboarding a new brand.
    
    Required: name, industry
    Recommended: website, specific_category, country, key_products
    Optional: everything else
    """
    
    class Meta:
        model = Brand
        fields = [
            # Required
            'name', 'brand_id', 'slug', 'industry',
            # Business info
            'company_size', 'founded_year', 'pricing_tier',
            # Location
            'country', 'city', 'operating_regions', 'region',
            # Products & audience
            'website', 'logo_url',
            'key_products', 'value_proposition', 'primary_audience',
            'known_competitors', 'brand_aliases',
            # Markets
            'target_markets', 'specific_category',
            # Other
            'description', 'metadata',
        ]
        extra_kwargs = {
            'slug': {'required': False},
            'brand_id': {'required': False},
            # Everything except name and industry is optional
            'company_size': {'required': False},
            'founded_year': {'required': False},
            'pricing_tier': {'required': False},
            'country': {'required': False},
            'city': {'required': False},
            'operating_regions': {'required': False},
            'key_products': {'required': False},
            'value_proposition': {'required': False},
            'primary_audience': {'required': False},
            'known_competitors': {'required': False},
            'brand_aliases': {'required': False},
        }
    
    def create(self, validated_data):
        """Create brand and log the creation."""
        user = self.context['request'].user if self.context.get('request') else None
        brand = Brand.objects.create(
            **validated_data,
            created_by=user if user and user.is_authenticated else None
        )
        return brand
