from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")

    # EPRC
    eprc_base_url: str = "https://eprc.me"
    eprc_username: str = Field(..., description="EPRC username (e.g. alexk)")
    eprc_password: str = Field(..., description="EPRC password")

    # Telegram
    telegram_bot_token: str = Field(..., description="From @BotFather")
    telegram_chat_id: int = Field(..., description="Your personal chat_id with the bot")

    # Behaviour
    timezone: str = "Asia/Jerusalem"
    default_warmup_km: float = 7.0   # applied to every interval/quality workout
    state_db_path: str = "./state.db"
    dry_run: bool = False


def load() -> Settings:
    return Settings()  # type: ignore[call-arg]
