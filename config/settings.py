"""
Django settings for marketing project.
Common settings shared across all microservices.
"""
import os
from pathlib import Path

# Load environment variables from .env file
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    # python-dotenv not installed, try manual loading
    env_path = Path(__file__).resolve().parent.parent / '.env'
    if env_path.exists():
        with open(env_path) as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith('#') and '=' in line:
                    key, value = line.split('=', 1)
                    os.environ.setdefault(key.strip(), value.strip())

# Build paths inside the project like this: BASE_DIR / 'subdir'.
BASE_DIR = Path(__file__).resolve().parent.parent

# SECURITY WARNING: keep the secret key used in production secret!
SECRET_KEY = os.environ.get('SECRET_KEY')
if not SECRET_KEY:
    if not DEBUG:
        raise ValueError("SECRET_KEY environment variable must be set in production!")
    SECRET_KEY = 'django-insecure-dev-key-only'  # Safe fallback for development only

# SECURITY WARNING: don't run with debug turned on in production!
DEBUG = os.environ.get('DEBUG', 'True') == 'True'

ALLOWED_HOSTS = os.environ.get('ALLOWED_HOSTS', 'localhost,127.0.0.1').split(',')

# Application definition
INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'django.contrib.humanize',  # For number formatting (intcomma filter)
    
    # Third-party
    'rest_framework',
    'rest_framework.authtoken',
    'corsheaders',
    'django.contrib.sites',
    'allauth',
    'allauth.account',
    'allauth.socialaccount',
    'allauth.socialaccount.providers.google',

    # Common utilities
    'app.common',

    # Accounts & multi-tenancy
    'app.accounts',

    # Microservices
    'app.brand',
    'app.decisionspace',
    'app.sampling',
    'app.framing',
    'app.influence',
    'app.action',
    'app.competitor',
    'app.attribution',
    'app.intelligence',
    'app.reports',
    'app.analytics',

    # Category Intelligence Engine
    'app.category',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'corsheaders.middleware.CorsMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    'allauth.account.middleware.AccountMiddleware',
    'app.accounts.middleware.OrgContextMiddleware',
]

ROOT_URLCONF = 'config.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'config.wsgi.application'

# Database - PostgreSQL by default, SQLite for testing
if os.environ.get('USE_SQLITE', '').lower() in ('true', '1', 'yes'):
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.sqlite3',
            'NAME': BASE_DIR / 'db.sqlite3',
        }
    }
elif os.environ.get('DATABASE_URL'):
    # Support DATABASE_URL for deployment platforms (Heroku, Railway, etc.)
    import dj_database_url
    DATABASES = {
        'default': dj_database_url.parse(os.environ.get('DATABASE_URL'))
    }
else:
    # Individual database credentials
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.postgresql',
            'NAME': os.environ.get('DB_NAME', 'marketing_db'),
            'USER': os.environ.get('DB_USER', 'postgres'),
            'PASSWORD': os.environ.get('DB_PASSWORD', 'postgres'),
            'HOST': os.environ.get('DB_HOST', 'localhost'),
            'PORT': os.environ.get('DB_PORT', '5432'),
        }
    }

# Password validation
AUTH_PASSWORD_VALIDATORS = [
    {
        'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator',
    },
]

# Internationalization
LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'UTC'
USE_I18N = True
USE_TZ = True

# Static files (CSS, JavaScript, Images)
STATIC_URL = 'static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'
STATICFILES_DIRS = [
    BASE_DIR / 'static',
]

# Media files
MEDIA_URL = 'media/'
MEDIA_ROOT = BASE_DIR / 'media'

# Default primary key field type
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# REST Framework settings
REST_FRAMEWORK = {
    'DEFAULT_PAGINATION_CLASS': 'rest_framework.pagination.PageNumberPagination',
    'PAGE_SIZE': 50,
    'DEFAULT_RENDERER_CLASSES': [
        'rest_framework.renderers.JSONRenderer',
    ],
    'DEFAULT_PARSER_CLASSES': [
        'rest_framework.parsers.JSONParser',
    ],
    'DEFAULT_AUTHENTICATION_CLASSES': [
        'rest_framework_simplejwt.authentication.JWTAuthentication',
        'rest_framework.authentication.SessionAuthentication',
    ],
    'DEFAULT_PERMISSION_CLASSES': [
        'rest_framework.permissions.IsAuthenticated',
    ],
}

# ── Sites framework (required by allauth) ────────────────────────────
SITE_ID = 1

# ── JWT settings ─────────────────────────────────────────────────────
from datetime import timedelta  # noqa: E402

SIMPLE_JWT = {
    'ACCESS_TOKEN_LIFETIME': timedelta(minutes=30),
    'REFRESH_TOKEN_LIFETIME': timedelta(days=7),
    'ROTATE_REFRESH_TOKENS': True,
}

# ── django-allauth settings ─────────────────────────────────────────
ACCOUNT_LOGIN_METHODS = {'email'}
ACCOUNT_SIGNUP_FIELDS = ['email*', 'password1*', 'password2*']
ACCOUNT_EMAIL_VERIFICATION = 'optional'

SOCIALACCOUNT_PROVIDERS = {
    'google': {
        'SCOPE': ['profile', 'email'],
        'AUTH_PARAMS': {'access_type': 'online'},
        'APP': {
            'client_id': os.environ.get('GOOGLE_OAUTH_CLIENT_ID', ''),
            'secret': os.environ.get('GOOGLE_OAUTH_SECRET', ''),
        },
    },
}

# CORS settings
CORS_ALLOWED_ORIGINS = [
    "http://localhost:3000",
    "http://localhost:5173",  # Vite default port
    "http://localhost:8000",
    "http://127.0.0.1:5173",
    "http://127.0.0.1:3000",
]

CORS_ALLOW_CREDENTIALS = True
CORS_ALLOW_ALL_ORIGINS = DEBUG  # Allow all in development
CORS_ALLOW_HEADERS = [
    "accept",
    "accept-encoding",
    "authorization",
    "content-type",
    "dnt",
    "origin",
    "user-agent",
    "x-csrftoken",
    "x-requested-with",
    "x-organization-id",
]

# OpenAI Configuration (dummy configs - replace with real keys)
OPENAI_API_KEY = os.environ.get('OPENAI_API_KEY', 'dummy-key-replace-me')
OPENAI_MODEL = os.environ.get('OPENAI_MODEL', 'gpt-5-mini')
OPENAI_GENERATION_MODEL = os.environ.get('OPENAI_GENERATION_MODEL', 'gpt-5-mini')  # For prompt generation
OPENAI_BASE_URL = os.environ.get('OPENAI_BASE_URL', 'https://api.openai.com/v1')

# ── Celery Configuration ──────────────────────────────────────────────────
CELERY_BROKER_URL = os.environ.get('CELERY_BROKER_URL', 'redis://localhost:6379/0')
CELERY_RESULT_BACKEND = os.environ.get('CELERY_RESULT_BACKEND', 'redis://localhost:6379/0')
CELERY_ACCEPT_CONTENT = ['json']
CELERY_TASK_SERIALIZER = 'json'
CELERY_RESULT_SERIALIZER = 'json'
CELERY_TIMEZONE = TIME_ZONE
CELERY_TASK_TRACK_STARTED = True
CELERY_TASK_TIME_LIMIT = 60 * 30  # 30 minutes hard limit
CELERY_TASK_SOFT_TIME_LIMIT = 60 * 25  # 25 minutes soft limit

# ── Influence Scoring Weights (configurable without code deploy) ──────────
INFLUENCE_FRAMING_POLARITY = {
    'positive': 1.0,
    'neutral': 0.0,
    'cautious': -0.4,
    'negative': -0.7,
    'risk_flagged': -1.0,
}

INFLUENCE_ROLE_MULTIPLIER = {
    'primary_recommendation': 1.0,
    'secondary_option': 0.6,
    'neutral_reference': 0.3,
    'negative_example': -0.8,
    'not_present': 0.0,
}

INFLUENCE_COMPARATIVE_BONUS = {
    'wins': 0.3,
    'loses': -0.3,
    'mixed': 0.0,
    'uncompared': 0.0,
}

INFLUENCE_OMISSION_PENALTY = -0.5

INFLUENCE_STAGE_WEIGHTS = {
    'awareness': 0.10,
    'consideration': 0.20,
    'comparison': 0.20,
    'trust / risk': 0.30,
    'conversion / choice': 0.20,
}

# ── Web Discovery (DEPRECATED — replaced by LLM web-flavor prompts) ──────
# SerpAPI and external web scraping removed in V6.  "Web-flavor" prompts are
# now generated via a single LLM call per stage (generic type only) that
# mimics Google PAA / Reddit question styles.  Web search is still used in
# the sampling step where prompts are executed against AI with web grounding.
# Legacy settings kept as no-ops so old .env files don't cause import errors.
SERPAPI_KEY = ''  # no longer used
WEB_DISCOVERY_ENABLED = 'false'  # no longer used

# ── Google Custom Search API (for Attribution Tracing Layer 2) ────────────
# Get your API key at: https://console.cloud.google.com/apis/credentials
# Create a search engine at: https://programmablesearchengine.google.com/
GOOGLE_SEARCH_API_KEY = os.environ.get('GOOGLE_SEARCH_API_KEY', 'your-google-search-api-key')
GOOGLE_SEARCH_ENGINE_ID = os.environ.get('GOOGLE_SEARCH_ENGINE_ID', 'your-search-engine-id')

# ── Pinecone Configuration (for Category Intelligence Engine) ─────────────
# Sign up at: https://www.pinecone.io/
PINECONE_API_KEY = os.environ.get('PINECONE_API_KEY', '')
PINECONE_INDEX_NAME = os.environ.get('PINECONE_INDEX_NAME', 'category-intelligence')
PINECONE_ENVIRONMENT = os.environ.get('PINECONE_ENVIRONMENT', 'us-east-1')

# ── Neo4j Configuration (for Category Intelligence Knowledge Graph) ───────
# Download: https://neo4j.com/download/
NEO4J_URI = os.environ.get('NEO4J_URI', 'bolt://localhost:7687')
NEO4J_USER = os.environ.get('NEO4J_USER', 'neo4j')
NEO4J_PASSWORD = os.environ.get('NEO4J_PASSWORD', '')
NEO4J_DATABASE = os.environ.get('NEO4J_DATABASE', 'neo4j')

# ── AI Provider API Keys (for multi-model Category Intelligence Engine) ────
GEMINI_API_KEY = os.environ.get('GEMINI_API_KEY', '')
ANTHROPIC_API_KEY = os.environ.get('ANTHROPIC_API_KEY', '')
PERPLEXITY_API_KEY = os.environ.get('PERPLEXITY_API_KEY', '')

# ── AI Provider Configuration (Category Intelligence multi-model support) ──
# Enable/disable providers and individual models here.  The Category
# Intelligence scan service uses ProviderRegistry to discover which
# providers are available at runtime.
AI_PROVIDER_CONFIG = {
    'openai': {
        'enabled': True,
        'default_model': 'gpt-4o-mini',
        'models': {
            'gpt-4o-mini': {'enabled': True, 'tier': 'A'},
            'gpt-4o': {'enabled': True, 'tier': 'B'},
            'gpt-5-mini': {'enabled': True, 'tier': 'A'},
            'gpt-5': {'enabled': True, 'tier': 'B'},
        },
    },
    'gemini': {
        'enabled': False,
        'default_model': 'gemini-2.0-flash',
        'models': {
            'gemini-2.0-flash': {'enabled': True, 'tier': 'A'},
            'gemini-2.0-pro': {'enabled': False, 'tier': 'B'},
        },
    },
    'anthropic': {
        'enabled': False,
        'default_model': 'claude-sonnet-4-5',
        'models': {
            'claude-sonnet-4-5': {'enabled': True, 'tier': 'B'},
            'claude-haiku-4-5': {'enabled': True, 'tier': 'A'},
        },
    },
    'perplexity': {
        'enabled': False,
        'default_model': 'sonar',
        'models': {
            'sonar': {'enabled': True, 'tier': 'A'},
            'sonar-pro': {'enabled': True, 'tier': 'B'},
        },
    },
}

