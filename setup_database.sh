#!/bin/bash

# Database Setup Script for Decision Space Engine
# This script helps set up PostgreSQL database for the project

set -e

echo "🚀 Setting up PostgreSQL database for Decision Space Engine"
echo ""

# Function to find PostgreSQL binaries
find_postgres_bin() {
    # Check common Homebrew locations
    if [ -f "/opt/homebrew/opt/postgresql@15/bin/psql" ]; then
        echo "/opt/homebrew/opt/postgresql@15/bin"
    elif [ -f "/usr/local/opt/postgresql@15/bin/psql" ]; then
        echo "/usr/local/opt/postgresql@15/bin"
    elif [ -f "/opt/homebrew/bin/psql" ]; then
        echo "/opt/homebrew/bin"
    elif [ -f "/usr/local/bin/psql" ]; then
        echo "/usr/local/bin"
    elif command -v psql &> /dev/null; then
        dirname $(which psql)
    else
        echo ""
    fi
}

# Find PostgreSQL binaries
PG_BIN_PATH=$(find_postgres_bin)

if [ -z "$PG_BIN_PATH" ]; then
    echo "❌ PostgreSQL binaries not found."
    echo ""
    echo "📦 Installing PostgreSQL via Homebrew..."
    
    if ! command -v brew &> /dev/null; then
        echo "❌ Homebrew is not installed. Please install Homebrew first:"
        echo "   /bin/bash -c \"\$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)\""
        exit 1
    fi
    
    brew install postgresql@15
    brew services start postgresql@15
    
    # Try to find again after installation
    PG_BIN_PATH=$(find_postgres_bin)
    
    if [ -z "$PG_BIN_PATH" ]; then
        echo "⚠️  PostgreSQL installed but binaries not in PATH."
        echo "   Please add PostgreSQL to your PATH:"
        echo "   export PATH=\"/opt/homebrew/opt/postgresql@15/bin:\$PATH\""
        echo ""
        echo "   Or run this script again after adding to PATH."
        exit 1
    fi
    
    echo "✅ PostgreSQL installed and started"
    echo ""
fi

# Add to PATH for this script
export PATH="$PG_BIN_PATH:$PATH"

# Get PostgreSQL version
PG_VERSION=$($PG_BIN_PATH/psql --version | awk '{print $3}' | cut -d. -f1,2)
echo "📊 PostgreSQL version: $($PG_BIN_PATH/psql --version)"
echo ""

# Set default values
DB_NAME=${DB_NAME:-marketing_db}
# On macOS with Homebrew, default user is current user, not postgres
DB_USER=${DB_USER:-$USER}
DB_PASSWORD=${DB_PASSWORD:-}

echo "📝 Database Configuration:"
echo "   Database Name: $DB_NAME"
echo "   Database User: $DB_USER"
if [ -n "$DB_PASSWORD" ]; then
    echo "   Database Password: [set]"
else
    echo "   Database Password: [not set - using peer authentication]"
fi
echo ""
echo "ℹ️  Note: On macOS, PostgreSQL typically uses peer authentication"
echo "   (no password needed for local connections)"
echo ""

# Check if database exists
if $PG_BIN_PATH/psql -U "$DB_USER" -lqt 2>/dev/null | cut -d \| -f 1 | grep -qw "$DB_NAME"; then
    echo "⚠️  Database '$DB_NAME' already exists."
    read -p "Do you want to drop and recreate it? (y/N): " -n 1 -r
    echo
    if [[ $R =~ ^[Yy]$ ]]; then
        echo "🗑️  Dropping existing database..."
        $PG_BIN_PATH/dropdb -U "$DB_USER" "$DB_NAME" 2>/dev/null || true
    else
        echo "✅ Using existing database '$DB_NAME'"
        exit 0
    fi
fi

# Create database
echo "📦 Creating database '$DB_NAME'..."

# Try with specified user first, then fall back to current user
if $PG_BIN_PATH/createdb -U "$DB_USER" "$DB_NAME" 2>/dev/null; then
    echo "✅ Database '$DB_NAME' created successfully with user '$DB_USER'!"
elif [ "$DB_USER" != "$USER" ] && $PG_BIN_PATH/createdb "$DB_NAME" 2>/dev/null; then
    echo "✅ Database '$DB_NAME' created successfully with current user '$USER'!"
    echo "⚠️  Note: Using current user '$USER' instead of '$DB_USER'"
    echo "   Update your .env file: DB_USER=$USER"
    DB_USER=$USER
else
    echo ""
    echo "❌ Failed to create database."
    echo ""
    echo "💡 Troubleshooting:"
    echo "   1. Try creating manually:"
    echo "      $PG_BIN_PATH/createdb $DB_NAME"
    echo ""
    echo "   2. Or create a PostgreSQL superuser:"
    echo "      $PG_BIN_PATH/createuser -s postgres"
    echo "      Then run this script again with DB_USER=postgres"
    echo ""
    echo "   3. Check PostgreSQL is running:"
    echo "      brew services list | grep postgresql"
    exit 1
fi

echo ""
echo "🎉 Setup complete! You can now run migrations:"
echo "   export USE_SQLITE=False"
echo "   export DB_USER=$DB_USER"
echo "   python manage.py migrate"
echo ""
echo "💡 Or add to your .env file:"
echo "   USE_SQLITE=False"
echo "   DB_USER=$DB_USER"
echo "   DB_NAME=$DB_NAME"

