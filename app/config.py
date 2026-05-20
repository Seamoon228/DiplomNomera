from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")

    app_name: str = "Fuel Type Resolver"
    app_env: str = "dev"
    database_url: str = "sqlite:///./data/app.db"
    recheck_cron: str = "0 3 * * *"

    avtocod_base_url: str = "https://avtocod.ru/proverkaavto"
    parser_attempts: int = 3
    parser_delay_seconds: float = 2.5
    parser_timeout_seconds: float = 30.0
    parser_use_playwright: bool = True
    parser_playwright_headless: bool = False
    parser_playwright_wait_ms: int = 15000
    parser_playwright_profile_dir: str = "./data/pw-profile"
    parser_playwright_extra_wait_ms: int = 12000
    parser_playwright_channel: str = "chrome"

    ttl_ok_days: int = 30
    ttl_unknown_days: int = 7
    ttl_error_days: int = 1
    recheck_poll_seconds: int = 30

    watch_dir: str = "./data/inbox"
    processed_dir: str = "./data/processed"
    failed_dir: str = "./data/failed"


settings = Settings()
