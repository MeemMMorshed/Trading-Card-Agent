from pydantic import Field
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
    ebay_client_id: str = ""
    ebay_client_secret: str = ""
    serpapi_api_key: str = ""
    serpapi_authorization_reference: str = ""
    serpapi_monthly_limit: int = Field(250, ge=0)
    serpapi_poll_seconds: int = Field(10800, ge=300)
    serpapi_no_cache: bool = False
    reduck_api_key: str = ""
    reduck_authorization_reference: str = ""
    reduck_device_id: str = ""
    reduck_run_limit: int = Field(100, ge=0)

    @property
    def ebay_ready(self):
        return bool(not self.simulation and self.ebay_client_id and self.ebay_client_secret)

    @property
    def serpapi_ready(self):
        return bool(not self.simulation and self.serpapi_api_key and
                    self.serpapi_authorization_reference and self.serpapi_monthly_limit)

    @property
    def reduck_ready(self):
        return bool(not self.simulation and self.reduck_api_key and
                    self.reduck_authorization_reference and self.reduck_device_id and self.reduck_run_limit)


config = Config()
