

import os
from dotenv import load_dotenv

# Load environment variables from the project root .env file
PROJECT_ROOT = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "..")
)
load_dotenv(os.path.join(PROJECT_ROOT, ".env"))


def value(name, default=""):
    return os.getenv(name, default).strip()


def status():
    return {
        "groq": "configured" if value("GROQ_API_KEY") else "offline_demo",
        "hindsight": "configured"
        if value("HINDSIGHT_API_KEY") and value("HINDSIGHT_BANK_ID")
        else "unavailable",
        # A key alone is not evidence of a running Tom/Jerry collaboration.
        "band": "blocked_unconfigured",
    }
