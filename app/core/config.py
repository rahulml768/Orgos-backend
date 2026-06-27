import os
from dotenv import load_dotenv

load_dotenv()

GROQ_API_KEY = os.getenv("GROQ_API_KEY")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
TAVILY_API_KEY = os.getenv("TAVILY_API_KEY")
# "gemini" (default) or "groq"
LLM_PROVIDER = os.getenv("LLM_PROVIDER", "gemini").strip().lower()

# Real AI-content detector (replaces the heuristic AI-likeness score when set).
# provider: "gptzero" | "sapling" | "originality". Falls back to heuristic if unset.
AI_DETECTOR_PROVIDER = os.getenv("AI_DETECTOR_PROVIDER", "").strip().lower()
AI_DETECTOR_API_KEY = os.getenv("AI_DETECTOR_API_KEY")

JWT_SECRET = os.getenv("JWT_SECRET", "change-me-in-production-use-long-random-string")
JWT_ALGORITHM = "HS256"
JWT_EXPIRE_HOURS = int(os.getenv("JWT_EXPIRE_HOURS", "168"))  # 7 days

SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_KEY = os.getenv("SUPABASE_KEY")

PIPEDREAM_CLIENT_ID = os.getenv("PIPEDREAM_CLIENT_ID")
PIPEDREAM_CLIENT_SECRET = os.getenv("PIPEDREAM_CLIENT_SECRET")
PIPEDREAM_PROJECT_ID = os.getenv("PIPEDREAM_PROJECT_ID")
PIPEDREAM_ENVIRONMENT = os.getenv("PIPEDREAM_ENVIRONMENT", "development")

SMTP_HOST = os.getenv("SMTP_HOST", "smtp.gmail.com")
SMTP_PORT = int(os.getenv("SMTP_PORT", "587"))
SMTP_USER = os.getenv("SMTP_USER")
SMTP_PASSWORD = os.getenv("SMTP_PASSWORD")
SMTP_FROM = os.getenv("SMTP_FROM")
SMTP_FROM_NAME = os.getenv("SMTP_FROM_NAME", "OrgOS")

CLERK_JWKS_URL = os.getenv(
    "CLERK_JWKS_URL",
    "https://healthy-hedgehog-91.clerk.accounts.dev/.well-known/jwks.json",
)
