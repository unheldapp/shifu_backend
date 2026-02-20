#!/bin/bash

# Helper script to free port 8000 if it's in use

PORT=${1:-8000}

echo "🔍 Checking port $PORT..."

# Find processes using the port
PIDS=$(lsof -ti :$PORT 2>/dev/null)

if [ -z "$PIDS" ]; then
    echo "✅ Port $PORT is free"
    exit 0
fi

echo "⚠️  Port $PORT is in use by:"
lsof -i :$PORT | grep LISTEN

echo ""
read -p "Kill these processes? (y/N): " -n 1 -r
echo

if [[ $R =~ ^[Yy]$ ]]; then
    echo "🛑 Killing processes..."
    echo $PIDS | xargs kill -9 2>/dev/null
    sleep 1
    
    # Verify port is free
    if lsof -ti :$PORT >/dev/null 2>&1; then
        echo "❌ Some processes couldn't be killed"
    else
        echo "✅ Port $PORT is now free"
    fi
else
    echo "ℹ️  Processes left running. Port $PORT still in use."
fi


