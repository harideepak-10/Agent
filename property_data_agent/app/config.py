"""Settings loaded from environment variables (or a .env file)."""
from __future__ import annotations

import os
from dataclasses import dataclass

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # python-dotenv is optional
    pass


@dataclass
class Settings:
    llm_provider: str = os.getenv("LLM_PROVIDER", "anthropic")  # "anthropic" | "groq"
    anthropic_api_key: str = os.getenv("ANTHROPIC_API_KEY", "")
    anthropic_model: str = os.getenv("ANTHROPIC_MODEL", "claude-sonnet-5-5")
    groq_api_key: str = os.getenv("GROQ_API_KEY", "")
    groq_model: str = os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile")
    db_path: str = os.getenv("DB_PATH", "property_data_agent.db")
    # How many questions to ask the owner in one follow-up message
    max_questions_per_message: int = int(os.getenv("MAX_QUESTIONS_PER_MESSAGE", "5"))
    company_name: str = os.getenv("COMPANY_NAME", "our team")


settings = Settings()
