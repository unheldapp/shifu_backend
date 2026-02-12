#!/bin/bash

# Complete Setup Script for Decision Space Engine
# This script sets up the entire project from scratch

set -e

echo "🚀 Setting up Decision Space Definition Engine"
echo "================================================"
echo ""

# Check Python version
if ! command -v python3 &> /dev/null; then
    echo "❌ Python 3 is not installed. Please install Python 3.8 or higher."
    exit 1
fi

PYTHON_VERSION=$(python3 --version | awk '{print $2}')
echo "✅ Python version: $PYTHON_VERSION"
echo ""

# Create virtual environment if it doesn't exist
if [ ! -d "venv" ]; then
    echo "📦 Creating virtual environment..."
    python3 -m venv venv
    echo "✅ Virtual environment created"
else
    echo "✅ Virtual environment already exists"
fi
echo ""

# Activate virtual environment
echo "🔌 Activating virtual environment..."
source venv/bin/activate
echo "✅ Virtual environment activated"
echo ""

# Upgrade pip
echo "📦 Upgrading pip..."
pip install --upgrade pip --quiet
echo "✅ Pip upgraded"
echo ""

# Install dependencies
echo "📦 Installing dependencies..."
pip install -r requirements.txt
echo "✅ Dependencies installed"
echo ""

# Check for .env file
if [ ! -f ".env" ]; then
    echo "⚠️  .env file not found. Creating from template..."
    cat > .env << EOF
# Django Settings
SECRET_KEY=$(python3 -c 'from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())')
DEBUG=True
ALLOWED_HOSTS=localhost,127.0.0.1

# Database Configuration (PostgreSQL)
# For development, you can use SQLite by setting USE_SQLITE=True
USE_SQLITE=False
DB_NAME=marketing_db
DB_USER=postgres
DB_PASSWORD=postgres
DB_HOST=localhost
DB_PORT=5432

# OpenAI Configuration
OPENAI_API_KEY=dummy-key-replace-me
OPENAI_MODEL=gpt-4
OPENAI_BASE_URL=https://api.openai.com/v1
EOF
    echo "✅ .env file created with generated SECRET_KEY"
else
    echo "✅ .env file already exists"
fi
echo ""

# Load environment variables
if [ -f ".env" ]; then
    export $(cat .env | grep -v '^#' | xargs)
fi

# Database setup
if [ "$USE_SQLITE" = "True" ] || [ "$USE_SQLITE" = "true" ]; then
    echo "📦 Using SQLite for development..."
    echo "✅ Database configured (SQLite)"
else
    echo "📦 Setting up PostgreSQL database..."
    if [ -f "setup_database.sh" ]; then
        chmod +x setup_database.sh
        ./setup_database.sh
    else
        echo "⚠️  setup_database.sh not found. Please set up PostgreSQL manually."
        echo "   Or set USE_SQLITE=True in .env to use SQLite for development."
    fi
fi
echo ""

# Run migrations
echo "📦 Running database migrations..."
python manage.py migrate
echo "✅ Migrations completed"
echo ""

# Create superuser (optional)
echo "👤 Create a superuser account? (y/N)"
read -p "> " -n 1 -r
echo
if [[ $R =~ ^[Yy]$ ]]; then
    python manage.py createsuperuser
fi
echo ""

echo "🎉 Setup complete!"
echo ""
echo "📋 Next steps:"
echo "   1. Activate virtual environment: source venv/bin/activate"
echo "   2. Start development server: python manage.py runserver"
echo "   3. Access admin panel: http://localhost:8000/admin/"
echo "   4. API endpoints: http://localhost:8000/api/decisionspace/"
echo ""

