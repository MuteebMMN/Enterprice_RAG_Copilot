import os
from functools import lru_cache
from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parents[2]

class Settings(BaseSettings):
    app_name: str = "Enterprise IT Support Agentic RAG Copilot"
    app_env: str = "development"
    openai_api_key: str = ""
    tavily_api_key: str = ""
    pinecone_api_key: str = ""
    pinecone_index_name: str = "fde-it-support-rag"
    pinecone_namespace: str = "company-it-kb"
    embedding_model: str = "text-embedding-3-small"
    openai_model: str = "gpt-4o-mini"
    groq_api_key: str = ""  # when set, Groq serves the chat model instead of OpenAI
    groq_model: str = "openai/gpt-oss-120b"
    top_k: int = 4
    retrieve_k: int = 10
    rerank_k: int = 3
    rerank_weak_score: float = -5.0  # top rerank score below this = clearly off-topic: skip the LLM, search the web
    company_profile: str = (
        "NovaCore Technologies, a software and cloud engineering company headquartered in Bengaluru, India "
        "(cloud platforms, data engineering, AI systems, enterprise software; founded 2019, about 420 employees). "
        "It is NOT an insurance company."
    )  # used to reject web results about a different company with a similar name
    rerank_model: str = "cross-encoder/ms-marco-MiniLM-L-6-v2"
    max_retries: int = 1
    langsmith_tracing: bool = False
    langsmith_api_key: str = ""
    langsmith_project: str = "enterprise-rag-copilot"
    langsmith_endpoint: str = "https://api.smith.langchain.com"
    jwt_secret: str
    jwt_expire_minutes: int = 60
    cookie_secure: bool = False
    demo_email: str = ""
    chat_rate_per_ip: int = 15
    chat_rate_per_user: int = 300
    hr_db_path: str = str(BASE_DIR / "data" / "hr.db")
    app_db_path: str = str(BASE_DIR / "data" / "app.db")
    audit_db_path: str = str(BASE_DIR / "data" / "audit.db")
    upload_dir: str = str(BASE_DIR / "uploads")
    sample_kb_dir: str = str(BASE_DIR / "data" / "sample_kb")

    model_config = SettingsConfigDict(env_file=str(BASE_DIR / ".env"), extra="forbid")




@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    # The LangSmith SDK reads os.environ, not our Settings object, so export the values it needs.
    if settings.langsmith_tracing and settings.langsmith_api_key:
        os.environ["LANGSMITH_TRACING"] = "true"
        os.environ["LANGSMITH_API_KEY"] = settings.langsmith_api_key
        os.environ["LANGSMITH_PROJECT"] = settings.langsmith_project
        os.environ["LANGSMITH_ENDPOINT"] = settings.langsmith_endpoint
    return settings
