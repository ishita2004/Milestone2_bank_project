"""All AI configuration comes from environment variables (see .env.example). Nothing secret is hard-coded."""
import os
from dataclasses import dataclass, field


def _f(name: str, default: str) -> float:
    return float(os.getenv(name, default))


def _env(name: str, default: str = "") -> str:
    """Treat unfilled .env.example placeholders such as <your-resource> as not set."""
    value = os.getenv(name, default) or ""
    return "" if "<" in value and ">" in value else value


def _i(name: str, default: str) -> int:
    return int(os.getenv(name, default))


@dataclass(frozen=True)
class Settings:
    # Azure OpenAI
    endpoint: str = field(default_factory=lambda: _env("AZURE_OPENAI_ENDPOINT").rstrip("/"))
    api_key: str = field(default_factory=lambda: _env("AZURE_OPENAI_API_KEY"))
    api_version: str = field(default_factory=lambda: os.getenv("AZURE_OPENAI_API_VERSION", "2025-04-01-preview"))
    chat_deployment: str = field(default_factory=lambda: _env("AZURE_OPENAI_CHAT_DEPLOYMENT"))
    embedding_deployment: str = field(default_factory=lambda: _env("AZURE_OPENAI_EMBEDDING_DEPLOYMENT"))
    # Optional separate endpoint/key for embeddings (if the embedding model lives in another resource)
    embedding_endpoint: str = field(default_factory=lambda: (os.getenv("AZURE_OPENAI_EMBEDDING_ENDPOINT") or _env("AZURE_OPENAI_ENDPOINT")).rstrip("/"))
    embedding_api_key: str = field(default_factory=lambda: os.getenv("AZURE_OPENAI_EMBEDDING_API_KEY") or _env("AZURE_OPENAI_API_KEY"))
    request_timeout_s: float = field(default_factory=lambda: _f("AZURE_OPENAI_TIMEOUT_SECONDS", "45"))
    max_retries: int = field(default_factory=lambda: _i("AZURE_OPENAI_MAX_RETRIES", "3"))

    # Blob
    storage_connection_string: str = field(default_factory=lambda: _env("AZURE_STORAGE_CONNECTION_STRING"))
    storage_container: str = field(default_factory=lambda: os.getenv("AZURE_STORAGE_CONTAINER", "bank-policies"))

    # Vector DB / RAG
    qdrant_url: str = field(default_factory=lambda: os.getenv("QDRANT_URL", "http://qdrant:6333"))
    collection: str = field(default_factory=lambda: os.getenv("QDRANT_COLLECTION", "bank_policies"))
    chunk_size_tokens: int = field(default_factory=lambda: _i("CHUNK_SIZE_TOKENS", "300"))
    chunk_overlap_tokens: int = field(default_factory=lambda: _i("CHUNK_OVERLAP_TOKENS", "50"))
    top_k: int = field(default_factory=lambda: _i("TOP_K", "4"))
    similarity_threshold: float = field(default_factory=lambda: _f("SIMILARITY_THRESHOLD", "0.43"))
    multi_query: bool = field(default_factory=lambda: os.getenv("MULTI_QUERY_RETRIEVAL", "false").lower() == "true")

    # Generation
    rag_prompt_version: str = field(default_factory=lambda: os.getenv("RAG_PROMPT_VERSION", "v3"))
    tx_prompt_version: str = field(default_factory=lambda: os.getenv("TX_PROMPT_VERSION", "v1"))
    temperature: float = field(default_factory=lambda: _f("TEMPERATURE", "0.2"))
    top_p: float = field(default_factory=lambda: _f("TOP_P", "0.9"))
    tx_temperature: float = field(default_factory=lambda: _f("TX_TEMPERATURE", "0.3"))
    max_output_tokens: int = field(default_factory=lambda: _i("MAX_OUTPUT_TOKENS", "1200"))
    reasoning_effort: str = field(default_factory=lambda: os.getenv("REASONING_EFFORT", "minimal"))
    max_input_chars: int = field(default_factory=lambda: _i("MAX_INPUT_CHARS", "2000"))
    max_input_tokens: int = field(default_factory=lambda: _i("MAX_INPUT_TOKENS", "500"))
    escalation_confidence: float = field(default_factory=lambda: _f("ESCALATION_CONFIDENCE", "0.5"))

    # Governance
    rate_limit_per_minute: int = field(default_factory=lambda: _i("AI_RATE_LIMIT_PER_MINUTE", "10"))
    db_path: str = field(default_factory=lambda: os.getenv("AI_DB", "/data/ai.db"))
    audit_log_path: str = field(default_factory=lambda: os.getenv("AI_AUDIT_LOG", "/data/audit.jsonl"))
    prompts_dir: str = field(default_factory=lambda: os.getenv("PROMPTS_DIR", "/app/prompts"))

    # Pricing (USD per 1M tokens) used for the cost estimate - check the Azure pricing page for your region/model.
    chat_input_price_per_1m: float = field(default_factory=lambda: _f("CHAT_INPUT_PRICE_PER_1M", "0.05"))
    chat_output_price_per_1m: float = field(default_factory=lambda: _f("CHAT_OUTPUT_PRICE_PER_1M", "0.40"))
    embedding_price_per_1m: float = field(default_factory=lambda: _f("EMBEDDING_PRICE_PER_1M", "0.02"))

    # Downstream services
    transaction_url: str = field(default_factory=lambda: os.getenv("TRANSACTION_SERVICE_URL", "http://transaction-service:8000"))
    account_url: str = field(default_factory=lambda: os.getenv("ACCOUNT_SERVICE_URL", "http://account-service:8000"))

    @property
    def azure_configured(self) -> bool:
        return bool(self.endpoint and self.api_key and self.chat_deployment)

    def public(self) -> dict:
        """Non-secret effective configuration (exposed at GET /ai/config)."""
        hidden = {"api_key", "embedding_api_key", "storage_connection_string"}
        return {k: v for k, v in self.__dict__.items() if k not in hidden}


settings = Settings()
