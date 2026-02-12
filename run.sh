#!/bin/bash

# Helper script to run Django commands with virtual environment activated
# Usage: ./run.sh migrate|runserver|createsuperuser|shell|test

# Activate virtual environment
source venv/bin/activate

# PostgreSQL is now the default database
# No need to set USE_SQLITE anymore

# Run the command
case "$1" in
    migrate)
        python manage.py migrate
        ;;
    runserver)
        python manage.py runserver
        ;;
    createsuperuser)
        python manage.py createsuperuser
        ;;
    shell)
        python manage.py shell
        ;;
    test)
        python manage.py test app.decisionspace
        ;;
    makemigrations)
        python manage.py makemigrations
        ;;
    *)
        echo "Usage: ./run.sh {migrate|runserver|createsuperuser|shell|test|makemigrations}"
        echo ""
        echo "Examples:"
        echo "  ./run.sh migrate          # Run database migrations"
        echo "  ./run.sh runserver        # Start development server"
        echo "  ./run.sh createsuperuser  # Create admin user"
        echo "  ./run.sh shell            # Open Django shell"
        echo "  ./run.sh test             # Run tests"
        exit 1
        ;;
esac

