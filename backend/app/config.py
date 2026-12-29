from pathlib import Path
from zoneinfo import ZoneInfo

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_ROOT = Path(__file__).resolve().parents[1]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=BACKEND_ROOT / ".env", extra="ignore")

    api_token: SecretStr = Field(default=SecretStr(""), validation_alias="MONITOR_API_TOKEN")
    openai_admin_key: SecretStr = Field(default=SecretStr(""), validation_alias="OPENAI_ADMIN_KEY")
    database_path: Path = Field(
        default=BACKEND_ROOT / "data" / "monitor.sqlite3",
        validation_alias="MONITOR_DATABASE_PATH",
    )
    timezone: str = Field(default="Australia/Brisbane", validation_alias="MONITOR_TIMEZONE")
    scheduler_enabled: bool = Field(default=True, validation_alias="MONITOR_SCHEDULER_ENABLED")
    browser_bridge_directory: Path | None = Field(
        default=None, validation_alias="MONITOR_BROWSER_BRIDGE_DIRECTORY"
    )
    codex_executable: Path | None = Field(default=None, validation_alias="MONITOR_CODEX_EXECUTABLE")
    central_executable: Path | None = Field(
        default=None, validation_alias="MONITOR_CENTRAL_EXECUTABLE"
    )
    central_licence_ids: list[str] = Field(
        default_factory=list, validation_alias="MONITOR_CENTRAL_LICENCE_IDS"
    )
    jetbrains_settings_root: Path = Field(
        default_factory=lambda: Path.home() / "Library/Application Support/JetBrains",
        validation_alias="MONITOR_JETBRAINS_SETTINGS_ROOT",
    )
    jetbrains_application_roots: list[Path] = Field(
        default_factory=lambda: [
            Path("/Applications"),
            Path.home() / "Applications",
            Path.home() / "Library/Application Support/JetBrains/Toolbox/apps",
        ],
        validation_alias="MONITOR_JETBRAINS_APPLICATION_ROOTS",
    )

    @field_validator("timezone")
    @classmethod
    def valid_timezone(cls, value: str) -> str:
        ZoneInfo(value)
        return value
