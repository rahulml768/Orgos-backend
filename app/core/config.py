import os
from dotenv import load_dotenv

load_dotenv()

GROQ_API_KEY = os.getenv("GROQ_API_KEY")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
DEEPSEEK_API_KEY = os.getenv("DEEPSEEK_API_KEY")
CEREBRAS_API_KEY = os.getenv("CEREBRAS_API_KEY")
XAI_API_KEY = os.getenv("XAI_API_KEY")  # xAI Grok
HF_TOKEN = os.getenv("HF_TOKEN") or os.getenv("HUGGINGFACE_API_KEY")
# Image generation: "huggingface" | "gemini" | "auto" (HF first if token set, else Gemini)
IMAGE_PROVIDER = os.getenv("IMAGE_PROVIDER", "auto").strip().lower()
HF_IMAGE_MODEL = os.getenv(
    "HF_IMAGE_MODEL", "black-forest-labs/FLUX.1-schnell",
).strip()
TAVILY_API_KEY = os.getenv("TAVILY_API_KEY")
# "gemini" (default), "deepseek", "cerebras", "grok" (xAI), or "groq".
# gemini/deepseek/cerebras/grok are the primary (non-Groq) providers;
# Groq is the rate-limit fallback in each case.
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
# Accept both generic SMTP_* names and the Gmail-specific aliases in .env
SMTP_USER = os.getenv("SMTP_USER") or os.getenv("GMAIL_USER")
SMTP_PASSWORD = os.getenv("SMTP_PASSWORD") or os.getenv("GMAIL_APP_PASSWORD")
SMTP_FROM = os.getenv("SMTP_FROM") or os.getenv("GMAIL_USER")
SMTP_FROM_NAME = os.getenv("SMTP_FROM_NAME") or os.getenv("SENDER_NAME") or "OrgOS"

FRONTEND_URL = os.getenv("FRONTEND_URL", "http://localhost:3000").rstrip("/")

CLERK_JWKS_URL = os.getenv(
    "CLERK_JWKS_URL",
    "https://healthy-hedgehog-91.clerk.accounts.dev/.well-known/jwks.json",
)
