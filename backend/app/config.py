"""Server-side configuration. Secrets come only from environment variables."""
import re
from functools import lru_cache
from urllib.parse import quote

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def clean_database_url(url: str) -> str:
    """Accept a pasted address: drop stray spaces and quotes, and encode symbols in the password."""
    url = url.strip().strip("'\"`").strip()
    m = re.fullmatch(r"(postgres(?:ql)?://[^:/@]+:)(.*)@([^@]+)", url, re.S)
    if not m:
        return url
    head, password, tail = m.groups()
    encoded = re.fullmatch(r"(?:[A-Za-z0-9._~!$&'()*+,;=-]|%[0-9A-Fa-f]{2})*", password)
    return f"{head}{password if encoded else quote(password, safe='')}@{tail}"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    environment: str = "development"          # development | production
    database_url: str = "postgresql://wfi:wfi@localhost:5432/wfi"
    db_pool_size: int = 6

    neo4j_uri: str = ""
    neo4j_username: str = "neo4j"
    neo4j_password: str = ""
    neo4j_database: str = "neo4j"
    graph_project_id: str = "dubai-operations-group"

    llm_provider: str = ""                    # groq | openai | anthropic | "" (deterministic fallback)
    llm_api_key: str = ""
    llm_model: str = ""
    llm_vision_model: str = ""                # reads attendance photos; has a default for groq
    llm_base_url: str = ""                    # any OpenAI-compatible endpoint
    llm_timeout_seconds: float = 25

    jwt_secret: str = ""
    demo_login_enabled: bool = True
    judge_access_code: str = ""               # empty = one-click judge entry
    admin_access_code: str = ""               # empty = admin sign-in disabled
    cors_origins: str = "http://localhost:3000"

    simulated_week_seconds: float = 0         # optional pause so the audience can follow

    @field_validator("database_url")
    @classmethod
    def _clean_url(cls, v: str) -> str:
        return clean_database_url(v)

    @property
    def is_production(self) -> bool:
        return self.environment.lower() == "production"

    @property
    def origins(self) -> list[str]:
        return [o.strip().rstrip("/") for o in self.cors_origins.split(",") if o.strip()]

    def check(self) -> None:
        from psycopg import ProgrammingError
        from psycopg.conninfo import conninfo_to_dict
        try:
            conninfo_to_dict(self.database_url)
        except ProgrammingError:
            # The driver's own message can contain the password, so it must not reach the logs.
            raise RuntimeError("DATABASE_URL is not a valid PostgreSQL address. Copy it again from Supabase.") from None
        if self.is_production:
            if len(self.jwt_secret) < 32:
                raise RuntimeError("JWT_SECRET must be at least 32 characters in production")
            if "localhost" in self.database_url:
                raise RuntimeError("DATABASE_URL is not set")
            if "PASSWORD" in self.database_url and "%5B" in self.database_url:
                raise RuntimeError("DATABASE_URL still contains the password placeholder")
            if "*" in self.origins:
                raise RuntimeError("CORS_ORIGINS must list exact origins in production")


@lru_cache
def settings() -> Settings:
    return Settings()
