"""Application configuration loaded from environment variables.

Secrets and connection details come from the environment (docker-compose,
Container Apps secrets). Graph credentials themselves are NOT stored here — they
live encrypted in the ``app_config`` table and are entered via the admin UI.
"""
from __future__ import annotations

import logging
from functools import lru_cache

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger("shared.config")

#: Placeholder signing key. Acceptable on a developer machine, never in production.
DEFAULT_SECRET_KEY = "dev-insecure-change-me"
MIN_SECRET_KEY_LENGTH = 32
# A real Fernet key is 44 characters; the Azure template's default is 72. Anything
# shorter is hashed into a key by shared.crypto, which makes a guessable value
# exactly as strong as the guess.
MIN_FERNET_KEY_LENGTH = 32
_PLACEHOLDER_ADMIN_PASSWORDS = frozenset({"change-me", "changeme"})

#: Microsoft's real endpoints. Named separately from the field defaults so
#: "has this been redirected?" is a comparison rather than a guess.
_DEFAULT_GRAPH_BASE_URL = "https://graph.microsoft.com/v1.0"
_DEFAULT_GRAPH_BETA_URL = "https://graph.microsoft.com/beta"
_DEFAULT_ARM_BASE_URL = "https://management.azure.com"

#: The three real addresses, as a set, so any caller holding an address can ask
#: whether it is Microsoft's without re-typing one of them.
MICROSOFT_ADDRESSES = frozenset(
    {_DEFAULT_GRAPH_BASE_URL, _DEFAULT_GRAPH_BETA_URL, _DEFAULT_ARM_BASE_URL}
)


def all_addresses_are_microsoft(*addresses: str) -> bool:
    """True when every address given is one of Microsoft's own.

    Used by :class:`worker.graph.GraphClient`, which can be handed addresses
    directly rather than through settings: it has to be able to tell "this
    client is pointed at Microsoft" from "this one is not", whatever the process
    settings happen to say.
    """
    return all(a.rstrip("/") in MICROSOFT_ADDRESSES for a in addresses)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # --- Database ---------------------------------------------------------
    # Async SQLAlchemy URL, e.g. postgresql+psycopg://user:pass@db:5432/copilotinsights
    database_url: str = Field(
        default="postgresql+psycopg://cowork:cowork@db:5432/copilotinsights",
        alias="DATABASE_URL",
    )
    # How many database connections this process may hold, and how many more it
    # may open under a burst. A page that asks the database several independent
    # questions now asks them at the same time (``shared.db.gather_reads``), so
    # one page view can hold one connection per question — eleven, on
    # Administration. The reasoning behind these two numbers, and the ceiling
    # they are sized against, is in ``shared/db.py``. Ignored on SQLite.
    db_pool_size: int = Field(default=10, ge=1, alias="DB_POOL_SIZE")
    db_max_overflow: int = Field(default=20, ge=0, alias="DB_MAX_OVERFLOW")

    # --- Security ---------------------------------------------------------
    # Signs session/JWT tokens for the password gate.
    secret_key: str = Field(default="dev-insecure-change-me", alias="SECRET_KEY")
    # Fernet key (urlsafe base64, 32 bytes) used to encrypt the secrets entered in Settings:
    # the app-registration client secret and the Azure OpenAI key.
    fernet_key: str = Field(default="", alias="FERNET_KEY")
    access_token_expire_minutes: int = Field(
        default=60 * 12, alias="ACCESS_TOKEN_EXPIRE_MINUTES"
    )
    # Reverse proxies in front of the API that append the connecting address to
    # X-Forwarded-For (Azure Container Apps ingress or one operator-managed proxy: 1). Sign-in
    # throttling reads the address that many entries from the RIGHT, because the
    # left-hand entries are supplied by the client and can be anything. Set 0 when
    # the API is reachable directly with no proxy, so the socket peer is used.
    trusted_proxy_hops: int = Field(default=1, ge=0, le=5, alias="TRUSTED_PROXY_HOPS")
    # Comma-separated extra hostnames (exact, or any subdomain) accepted for the
    # Azure OpenAI endpoint, for an API-management gateway in front of the model.
    # Azure's own hostnames are always accepted. See shared.llm.normalise_endpoint.
    aoai_extra_host_suffixes: str = Field(default="", alias="AOAI_ALLOWED_HOST_SUFFIXES")

    # Optional first-run admin bootstrap (created only if no users exist).
    admin_username: str | None = Field(default=None, alias="ADMIN_USERNAME")
    admin_password: str | None = Field(default=None, alias="ADMIN_PASSWORD")

    # --- App --------------------------------------------------------------
    app_env: str = Field(default="development", alias="APP_ENV")
    log_level: str = Field(default="INFO", alias="LOG_LEVEL")
    # Directory holding the built frontend bundle (served by the API in prod).
    frontend_dist: str = Field(default="frontend/dist", alias="FRONTEND_DIST")
    # External origin of this deployment, e.g. https://insights.strantheavy.example.
    # Only needed when running behind a proxy that does not set forwarded
    # headers; it determines the Entra redirect URI. Leave blank to infer.
    public_base_url: str = Field(default="", alias="PUBLIC_BASE_URL")

    # --- Collection tuning ------------------------------------------------
    ingest_concurrency: int = Field(default=15, alias="INGEST_CONCURRENCY")
    default_backfill_days: int = Field(default=30, alias="DEFAULT_BACKFILL_DAYS")

    # --- Where Microsoft's APIs live (the scale test, and nothing else) ---
    # The scale test proves the product copes with 25,000 users, which no real
    # tenant here has, so it runs against a simulated Graph (`tests/scale/`).
    # `docs/scale-test.md` requires the app to be pointed at it "through
    # configuration only: no code paths change for the test" — so the three
    # base URLs are settings rather than constants. Every default is
    # Microsoft's real endpoint, and a production start refuses to run with any
    # of them changed (see _refuse_insecure_production below).
    graph_base_url: str = Field(
        default=_DEFAULT_GRAPH_BASE_URL, alias="GRAPH_BASE_URL"
    )
    graph_beta_url: str = Field(
        default=_DEFAULT_GRAPH_BETA_URL, alias="GRAPH_BETA_URL"
    )
    arm_base_url: str = Field(default=_DEFAULT_ARM_BASE_URL, alias="ARM_BASE_URL")
    # A fixed bearer string used instead of acquiring a real one from Entra.
    # Required whenever the endpoints above are redirected: see
    # worker.graph.GraphAuth, which refuses to send a tenant's real token to an
    # address that is not Microsoft's.
    graph_static_token: str = Field(default="", alias="GRAPH_STATIC_TOKEN")

    # --- Conversation analysis (Azure OpenAI) ---------------------------------------
    # Tasks analysed at once. Keep modest for Azure OpenAI rate limits.
    analysis_concurrency: int = Field(default=4, alias="ANALYSIS_CONCURRENCY")
    # Most tasks analysed in one run, so a first run over a long history is
    # spread across several scheduled runs rather than one large bill.
    analysis_max_tasks: int = Field(default=300, alias="ANALYSIS_MAX_TASKS")

    # --- The prompts-only rollout -----------------------------------------
    # Both of these are off by default, and both exist for one reason
    # (``docs/specs/prompts-only-retention.md``). This product stopped storing
    # what Copilot replied, which moves the Brief judge's prompt version and
    # the frustration classifier's version. A moved version normally means the
    # next scheduled run judges everything stored under the old one again —
    # a paid run nobody asked for, caused by a privacy change rather than by
    # anything anybody wrote. The decision on record is that the prompt-only
    # definitions are validated before any new paid analysis, so neither
    # version moving can spend money on its own.
    #
    # Judge again, on prompts alone, the conversations whose stored judgement
    # was made while Copilot's replies were still there — the rows the cleanup
    # marked (``conversation_analysis.legacy_basis``). Those rows keep their
    # scores and an ordinary run leaves them alone; this setting is the
    # deliberate, paid act of revisiting them. Conversations with no such
    # marker — every new one — are analysed exactly as configured whatever this
    # says, so turning it off disables nothing that is running today.
    analysis_rejudge_legacy: bool = Field(default=False, alias="ANALYSIS_REJUDGE_LEGACY")
    # The frustration classifier definition somebody has approved. It must
    # equal ``worker.frustration.VERSION`` exactly before the classifier will
    # assess anything at all. The prompts-only corrective-instruction
    # definition is itself the thing awaiting calibration, so while this is
    # unset a run reports that it did nothing rather than assessing a backlog
    # of prompts against a definition nobody has validated.
    frustration_approved_version: str = Field(
        default="", alias="FRUSTRATION_APPROVED_VERSION"
    )

    @property
    def is_production(self) -> bool:
        return self.app_env.lower() in {"production", "prod"}

    @property
    def endpoints_redirected(self) -> bool:
        """True when any Microsoft endpoint has been pointed somewhere else.

        Only the scale test does this. It is read in two places, for opposite
        reasons: production refuses to start redirected at all, and
        :class:`worker.graph.GraphAuth` refuses to acquire a real token while it
        is true.
        """
        return (
            self.graph_base_url != _DEFAULT_GRAPH_BASE_URL
            or self.graph_beta_url != _DEFAULT_GRAPH_BETA_URL
            or self.arm_base_url != _DEFAULT_ARM_BASE_URL
        )

    @model_validator(mode="after")
    def _refuse_insecure_production(self) -> "Settings":
        """Fail closed: a production start with a guessable key is a mis-deployment.

        Anyone who knows SECRET_KEY can sign a token that says ``role: admin``, so
        running production on the published placeholder is equivalent to having no
        sign-in at all. Outside production the placeholder is allowed (with a
        warning) so ``docker compose up`` and the test suite keep working.
        """
        if not self.secret_key.strip():
            self.secret_key = DEFAULT_SECRET_KEY
        if not self.is_production:
            if self.secret_key == DEFAULT_SECRET_KEY:
                logger.warning(
                    "SECRET_KEY is the development placeholder. Fine locally; "
                    "never for a deployment other people can reach."
                )
            if self.endpoints_redirected:
                logger.warning(
                    "Microsoft endpoints are redirected away from graph.microsoft.com "
                    "— this is the scale test's simulated Graph. No real tenant is "
                    "being read."
                )
            return self

        problems: list[str] = []
        if self.secret_key == DEFAULT_SECRET_KEY or len(self.secret_key) < MIN_SECRET_KEY_LENGTH:
            problems.append(
                f"SECRET_KEY must be a random value of at least {MIN_SECRET_KEY_LENGTH} "
                "characters (it signs every session; anyone who knows it can sign in "
                "as an administrator)"
            )
        if len(self.fernet_key.strip()) < MIN_FERNET_KEY_LENGTH:
            problems.append(
                f"FERNET_KEY must be a generated key of at least {MIN_FERNET_KEY_LENGTH} "
                "characters (it encrypts the app-registration client secret and the "
                "Azure OpenAI key)"
            )
        if (self.admin_password or "").strip().lower() in _PLACEHOLDER_ADMIN_PASSWORDS:
            problems.append("ADMIN_PASSWORD is still the placeholder value")
        if self.endpoints_redirected:
            # A production instance reading a simulated Graph would report
            # invented activity about real named people, and nothing on screen
            # would say so. The setting exists for the scale test only.
            problems.append(
                "GRAPH_BASE_URL, GRAPH_BETA_URL or ARM_BASE_URL has been pointed "
                "away from Microsoft (those settings exist for the scale test, "
                "not for a deployment)"
            )
        if self.graph_static_token.strip():
            problems.append(
                "GRAPH_STATIC_TOKEN is set (it replaces the real sign-in to "
                "Microsoft and exists for the scale test only)"
            )
        if problems:
            raise ValueError(
                "Refusing to start with APP_ENV=production: "
                + "; ".join(problems)
                + ". Generate values with: python -c \"import secrets; "
                "print(secrets.token_urlsafe(64))\""
            )
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
