from pydantic_settings import BaseSettings, SettingsConfigDict


class Config(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
    database_url: str = "sqlite:///./cards.db"
    redis_url: str = "redis://localhost:6379/0"
    dashboard_user: str = "admin"
    dashboard_password: str = "local-demo"
    simulation: bool = True
    llm_base_url: str = "https://api.openai.com/v1"
    llm_model: str = "gpt-4o-mini"
    llm_api_key: str = ""
    pokemon_api_key: str = ""
    telegram_token: str = ""
    telegram_chat_id: str = ""


config = Config()
