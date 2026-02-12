#!/usr/bin/env python
"""
Test script to verify API endpoints and OpenAI integration
"""
import os
import sys
import django

# Setup Django
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

from django.conf import settings
from django.test import Client
import json

def test_health_check():
    """Test health check endpoint"""
    print("🔍 Testing health check endpoint...")
    client = Client()
    response = client.get('/api/decisionspace/health/')
    print(f"   Status: {response.status_code}")
    if response.status_code == 200:
        data = json.loads(response.content)
        print(f"   Response: {data}")
        return True
    return False

def test_openai_config():
    """Test OpenAI configuration"""
    print("\n🔍 Testing OpenAI configuration...")
    api_key = settings.OPENAI_API_KEY
    if api_key and api_key not in ['dummy-key-replace-me', 'your-actual-api-key-here']:
        print(f"   ✅ API Key loaded: {api_key[:20]}...")
        print(f"   Model: {settings.OPENAI_MODEL}")
        print(f"   Base URL: {settings.OPENAI_BASE_URL}")
        return True
    else:
        print(f"   ❌ API Key not set or using default: {api_key}")
        print("   Please check your .env file")
        return False

def test_create_decision_space():
    """Test creating a decision space"""
    print("\n🔍 Testing decision space creation...")
    client = Client()
    data = {
        'brand_id': 'test-brand-api',
        'brand_name': 'Test Brand API',
        'vertical': 'flights'
    }
    response = client.post(
        '/api/decisionspace/spaces/',
        data=json.dumps(data),
        content_type='application/json'
    )
    print(f"   Status: {response.status_code}")
    if response.status_code in [200, 201]:
        result = json.loads(response.content)
        print(f"   ✅ Created Decision Space ID: {result.get('id')}")
        return result.get('id')
    else:
        print(f"   ❌ Error: {response.content.decode()}")
        return None

def main():
    print("=" * 50)
    print("API Test Suite")
    print("=" * 50)
    
    # Test OpenAI config
    openai_ok = test_openai_config()
    
    # Test health check
    health_ok = test_health_check()
    
    # Test creating decision space
    space_id = test_create_decision_space()
    
    print("\n" + "=" * 50)
    print("Summary")
    print("=" * 50)
    print(f"OpenAI Config: {'✅ OK' if openai_ok else '❌ NOT CONFIGURED'}")
    print(f"Health Check: {'✅ OK' if health_ok else '❌ FAILED'}")
    print(f"Create Space: {'✅ OK' if space_id else '❌ FAILED'}")
    
    if not openai_ok:
        print("\n⚠️  To fix OpenAI config:")
        print("   1. Make sure .env file exists in project root")
        print("   2. Set OPENAI_API_KEY=your-actual-key in .env")
        print("   3. Restart Django server")

if __name__ == '__main__':
    main()

