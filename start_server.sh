#!/bin/bash

# Start Django server with environment variables loaded

# Activate virtual environment
source venv/bin/activate

# Load .env file if it exists
if [ -f .env ]; then
    export $(cat .env | grep -v '^#' | xargs)
    echo "✅ Loaded environment variables from .env"
fi

# Check if OpenAI API key is set
if [ -z "$OPENAI_API_KEY" ] || [ "$OPENAI_API_KEY" = "dummy-key-replace-me" ]; then
    echo "⚠️  Warning: OPENAI_API_KEY not set or using dummy key"
    echo "   Set it with: export OPENAI_API_KEY='your-key'"
    echo "   Or create a .env file with OPENAI_API_KEY=your-key"
    echo ""
fi

# Start server
echo "🚀 Starting Django development server..."
python manage.py runserver


