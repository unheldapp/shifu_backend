"""
Management command to create hierarchical category test data.

Sets up:
- Industry: Beauty & Personal Care
- Category: Skincare India (uses skincare_india.json brand registry)
- Subcategories: Face Wash, Moisturizer, Sunscreen, Serum
"""

from django.core.management.base import BaseCommand
from app.category.models import CategoryProfile


class Command(BaseCommand):
    help = 'Create hierarchical category test data'

    def handle(self, *args, **options):
        self.stdout.write(self.style.SUCCESS('Creating hierarchical category structure...'))

        # Industry
        beauty, created = CategoryProfile.objects.get_or_create(
            slug='beauty-personal-care',
            defaults={
                'name': 'Beauty & Personal Care',
                'level': 'industry',
                'display_name': 'beauty and personal care',
                'industry': 'other',
                'description': 'Beauty and personal care products industry',
                'is_active': True,
            }
        )
        if created:
            self.stdout.write(f'Created industry: {beauty.name}')
        else:
            self.stdout.write(f'Industry already exists: {beauty.name}')

        # Category
        skincare, created = CategoryProfile.objects.get_or_create(
            slug='skincare-india',
            defaults={
                'name': 'Skincare India',
                'level': 'category',
                'parent': beauty,
                'display_name': 'skincare',
                'industry': 'other',
                'description': 'Skincare products in India',
                'key_entities': {
                    'concerns': ['acne', 'aging', 'dark spots', 'dryness', 'sensitivity', 'sun damage'],
                    'ingredients': ['niacinamide', 'hyaluronic acid', 'salicylic acid', 'retinol', 'vitamin c', 'ceramides'],
                    'features': ['gentle', 'dermatologist tested', 'non-comedogenic', 'fragrance-free', 'broad spectrum']
                },
                'buyer_personas': [
                    {'name': 'Acne Fighter', 'traits': ['acne-prone', 'oily skin']},
                    {'name': 'Anti-Aging', 'traits': ['concerned about aging', 'mature skin']},
                    {'name': 'Sensitive Skin', 'traits': ['sensitive', 'gentle products']},
                    {'name': 'Budget Buyer', 'traits': ['price-conscious', 'value seeker']},
                ],
                'target_regions': ['India'],
                'is_active': True,
            }
        )
        if created:
            self.stdout.write(f'Created category: {skincare.name}')
        else:
            self.stdout.write(f'Category already exists: {skincare.name}')

        # Subcategories
        subcategories = [
            {
                'name': 'Face Wash',
                'slug': 'face-wash-india',
                'display_name': 'face wash',
                'description': 'Face cleansers and face washes for Indian skin',
                'sub_categories': ['gel face wash', 'foam cleanser', 'cream cleanser', 'micellar water'],
                'key_entities': {
                    'product_types': ['face wash', 'cleanser', 'facial foam'],
                    'concerns': ['acne', 'oily skin', 'blackheads', 'pores'],
                    'ingredients': ['salicylic acid', 'tea tree', 'charcoal', 'neem'],
                    'attributes': ['gentle', 'sulfate-free', 'pH balanced'],
                },
                'buyer_personas': [
                    {'name': 'Acne Fighter', 'traits': ['acne-prone']},
                    {'name': 'Gentle Skin', 'traits': ['sensitive']},
                    {'name': 'Budget Buyer', 'traits': ['price-conscious']},
                ],
            },
            {
                'name': 'Face Moisturizer',
                'slug': 'face-moisturizer-india',
                'display_name': 'face moisturizer',
                'description': 'Face moisturizers and creams for Indian climate',
                'sub_categories': ['day cream', 'night cream', 'gel moisturizer', 'SPF moisturizer'],
                'key_entities': {
                    'product_types': ['moisturizer', 'face cream', 'night cream'],
                    'concerns': ['dryness', 'aging', 'dullness'],
                    'ingredients': ['hyaluronic acid', 'niacinamide', 'ceramides'],
                    'attributes': ['lightweight', 'non-comedogenic', 'hydrating'],
                },
                'buyer_personas': [
                    {'name': 'Dry Skin', 'traits': ['needs hydration']},
                    {'name': 'Anti-Aging', 'traits': ['concerned about aging']},
                    {'name': 'Budget Buyer', 'traits': ['price-conscious']},
                ],
            },
            {
                'name': 'Sunscreen',
                'slug': 'sunscreen-india',
                'display_name': 'sunscreen',
                'description': 'Sunscreens and sun protection for Indian climate',
                'sub_categories': ['chemical sunscreen', 'mineral sunscreen', 'hybrid sunscreen', 'tinted sunscreen'],
                'key_entities': {
                    'product_types': ['sunscreen', 'SPF', 'sun protection', 'UV block'],
                    'concerns': ['sun damage', 'tanning', 'dark spots', 'photoaging'],
                    'ingredients': ['zinc oxide', 'titanium dioxide', 'avobenzone'],
                    'attributes': ['broad spectrum', 'water resistant', 'no white cast'],
                },
                'buyer_personas': [
                    {'name': 'Daily Wearer', 'traits': ['uses sunscreen daily']},
                    {'name': 'Outdoor Active', 'traits': ['sports', 'outdoor activities']},
                    {'name': 'Dark Skin', 'traits': ['no white cast priority']},
                ],
            },
            {
                'name': 'Serum',
                'slug': 'serum-india',
                'display_name': 'serum',
                'description': 'Face serums and treatments for targeted skincare',
                'sub_categories': ['vitamin c serum', 'niacinamide serum', 'hyaluronic serum', 'retinol serum'],
                'key_entities': {
                    'product_types': ['serum', 'face serum', 'treatment'],
                    'concerns': ['dark spots', 'fine lines', 'uneven skin tone', 'large pores'],
                    'ingredients': ['vitamin c', 'niacinamide', 'hyaluronic acid', 'retinol'],
                    'attributes': ['concentrated', 'fast-absorbing', 'targeted'],
                },
                'buyer_personas': [
                    {'name': 'Advanced User', 'traits': ['experienced with skincare']},
                    {'name': 'Spot Treatment', 'traits': ['targeting specific issues']},
                    {'name': 'Premium Buyer', 'traits': ['willing to invest in quality']},
                ],
            },
        ]

        for subcat_data in subcategories:
            subcat, created = CategoryProfile.objects.get_or_create(
                slug=subcat_data['slug'],
                defaults={
                    'name': subcat_data['name'],
                    'level': 'subcategory',
                    'parent': skincare,
                    'display_name': subcat_data['display_name'],
                    'industry': 'other',
                    'description': subcat_data['description'],
                    'sub_categories': subcat_data['sub_categories'],
                    'key_entities': subcat_data['key_entities'],
                    'buyer_personas': subcat_data['buyer_personas'],
                    'target_regions': ['India'],
                    'is_active': True,
                }
            )
            if created:
                self.stdout.write(f'Created subcategory: {subcat.name}')
            else:
                self.stdout.write(f'Subcategory already exists: {subcat.name}')

        self.stdout.write(self.style.SUCCESS('Hierarchical category structure created successfully!'))

        # Test the hierarchy
        self.stdout.write('\n' + self.style.WARNING('Testing the hierarchy:'))
        
        # Test brand registry resolution
        for subcat_slug in ['face-wash-india', 'face-moisturizer-india', 'sunscreen-india', 'serum-india']:
            try:
                subcat = CategoryProfile.objects.get(slug=subcat_slug)
                registry_slug = subcat.brand_registry_slug
                display_name = subcat.prompt_display_name
                self.stdout.write(f'Subcategory: {subcat.name}')
                self.stdout.write(f'  Display name for prompts: "{display_name}"')
                self.stdout.write(f'  Brand registry slug: {registry_slug}')
                self.stdout.write(f'  Parent: {subcat.parent.name if subcat.parent else "None"}')
                self.stdout.write('')
            except CategoryProfile.DoesNotExist:
                self.stdout.write(f'Subcategory {subcat_slug} not found')