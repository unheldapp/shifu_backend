#!/bin/bash

# Simple API test script using curl

echo "🧪 Testing Decision Space API"
echo "=============================="
echo ""

# Load .env if it exists
if [ -f .env ]; then
    export $(cat .env | grep -v '^#' | xargs)
fi

# Test 1: Health Check
echo "1️⃣  Testing Health Check..."
HEALTH=$(curl -s http://localhost:8000/api/decisionspace/health/)
echo "   Response: $HEALTH"
echo ""

# Test 2: List Decision Spaces
echo "2️⃣  Testing List Decision Spaces..."
SPACES=$(curl -s http://localhost:8000/api/decisionspace/spaces/)
echo "   Response: $SPACES"
echo ""

# Test 3: Create Decision Space
echo "3️⃣  Testing Create Decision Space..."
CREATE_RESPONSE=$(curl -s -X POST http://localhost:8000/api/decisionspace/spaces/ \
  -H "Content-Type: application/json" \
  -d '{
    "brand_id": "test-brand-curl",
    "brand_name": "Test Brand via curl",
    "vertical": "flights"
  }')
echo "   Response: $CREATE_RESPONSE"
echo ""

# Extract ID if created
SPACE_ID=$(echo $CREATE_RESPONSE | python3 -c "import sys, json; data=json.load(sys.stdin); print(data.get('id', ''))" 2>/dev/null)

if [ ! -z "$SPACE_ID" ]; then
    echo "✅ Decision Space created with ID: $SPACE_ID"
    echo ""
    
    # Test 4: Get Decision Space Details
    echo "4️⃣  Testing Get Decision Space Details..."
    DETAILS=$(curl -s http://localhost:8000/api/decisionspace/spaces/$SPACE_ID/)
    echo "   Response: $DETAILS"
    echo ""
    
    # Test 5: Apply Template
    echo "5️⃣  Testing Apply Template..."
    TEMPLATE_RESPONSE=$(curl -s -X POST http://localhost:8000/api/decisionspace/spaces/$SPACE_ID/apply-template/)
    echo "   Response: $TEMPLATE_RESPONSE"
    echo ""
fi

# Test OpenAI Config
echo "6️⃣  Checking OpenAI Configuration..."
source venv/bin/activate
OPENAI_KEY=$(python -c "from django.conf import settings; key = settings.OPENAI_API_KEY; print('✅ Configured' if key and key not in ['dummy-key-replace-me', 'your-actual-api-key-here'] else '❌ Not configured (still using default)')" 2>/dev/null)
echo "   $OPENAI_KEY"
echo ""

echo "=============================="
echo "✅ Tests complete!"
echo ""
echo "💡 If OpenAI shows 'Not configured', make sure:"
echo "   1. Your .env file has OPENAI_API_KEY=your-real-key"
echo "   2. You've restarted the Django server after updating .env"


