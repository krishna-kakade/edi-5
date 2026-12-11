import os
from pathlib import Path
from dotenv import load_dotenv

# Base Paths
BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

UPLOADS_DIR = BASE_DIR / "uploads"
RESULTS_DIR = BASE_DIR / "results"
REPORTS_DIR = BASE_DIR / "reports"
SAMPLE_CASES_DIR = BASE_DIR / "sample_cases"

# Ensure directories exist
for directory in (UPLOADS_DIR, RESULTS_DIR, REPORTS_DIR, SAMPLE_CASES_DIR):
    directory.mkdir(parents=True, exist_ok=True)

# Configuration values
_raw_db_url = os.getenv("DATABASE_URL", "").strip()
if _raw_db_url and _raw_db_url.startswith("sqlite:///./"):
    # Resolve relative sqlite path against BASE_DIR so it works regardless of CWD
    _rel_db = _raw_db_url.replace("sqlite:///./", "", 1)
    DATABASE_URL = f"sqlite:///{BASE_DIR / _rel_db}"
else:
    DATABASE_URL = _raw_db_url or f"sqlite:///{BASE_DIR / 'visionguard.db'}"

MAX_UPLOAD_SIZE_MB = int(os.getenv("MAX_UPLOAD_SIZE_MB") or "10")
MAX_UPLOAD_SIZE_BYTES = MAX_UPLOAD_SIZE_MB * 1024 * 1024

ALLOWED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}
ALLOWED_MIME_TYPES = {
    "image/jpeg",
    "image/png",
    "image/webp"
}

FACT_CHECK_API_KEY = os.getenv("FACT_CHECK_API_KEY", "").strip()
AI_MODEL_NAME = os.getenv("AI_MODEL_NAME", "").strip() or "Ateeqq/ai-vs-human-image-detector"
NLI_MODEL_NAME = os.getenv("NLI_MODEL_NAME", "").strip() or "cross-encoder/nli-deberta-v3-small"
