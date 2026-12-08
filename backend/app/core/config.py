import re
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL, make_url

BACKEND_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="CLOUDFUSION_",
        env_file=(BACKEND_DIR.parent / ".env", BACKEND_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,
    )

    cors_origins: list[str] = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ]
    database_url: SecretStr | None = None
    postgres_db: str = Field("cloudfusion", validation_alias="POSTGRES_DB")
    postgres_user: str = Field("cloudfusion", validation_alias="POSTGRES_USER")
    postgres_password: SecretStr | None = Field(None, validation_alias="POSTGRES_PASSWORD")
    postgres_host: str = Field("127.0.0.1", validation_alias="POSTGRES_HOST")
    postgres_port: int = Field(5433, validation_alias="POSTGRES_PORT")
    jenkins_enabled: bool = Field(False, validation_alias="JENKINS_ENABLED")
    jenkins_cloud_enabled: bool = Field(False, validation_alias="JENKINS_CLOUD_ENABLED")
    jenkins_base_url: str = Field("", validation_alias="JENKINS_BASE_URL", repr=False)
    jenkins_username: SecretStr = Field(SecretStr(""), validation_alias="JENKINS_USERNAME")
    jenkins_api_token: SecretStr = Field(SecretStr(""), validation_alias="JENKINS_API_TOKEN")
    jenkins_request_timeout: float = Field(5, gt=0, le=30, validation_alias="JENKINS_REQUEST_TIMEOUT_SECONDS")
    jenkins_poll_interval: float = Field(5, ge=1, le=60, validation_alias="JENKINS_POLL_INTERVAL_SECONDS")
    jenkins_workflow_timeout: int = Field(5400, ge=60, le=86400, validation_alias="JENKINS_WORKFLOW_TIMEOUT_SECONDS")

    @model_validator(mode="after")
    def validate_jenkins(self):
        if not self.jenkins_enabled:
            return self
        url = self.jenkins_base_url
        try:
            parsed = urlsplit(url)
            port = parsed.port
        except ValueError:
            raise ValueError("JENKINS_BASE_URL must be a valid HTTP(S) controller URL") from None
        if (parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username is not None
                or parsed.query or parsed.fragment or port == 0 or any(ord(c) < 33 for c in url)
                or not re.fullmatch(r"[A-Za-z0-9.:\[\]-]+", parsed.netloc)
                or not re.fullmatch(r"(?:/[A-Za-z0-9_-]+)*/?", parsed.path)):
            raise ValueError("JENKINS_BASE_URL must be an HTTP(S) controller URL without credentials or query")
        username = self.jenkins_username.get_secret_value()
        token = self.jenkins_api_token.get_secret_value()
        if not re.fullmatch(r"[^:\s\x00-\x1f\x7f]+", username) or not re.fullmatch(r"[!-~]+", token):
            raise ValueError("Set a valid JENKINS_USERNAME and JENKINS_API_TOKEN to enable the integration")
        return self

    def sqlalchemy_url(self) -> URL:
        if self.database_url is not None:
            return make_url(self.database_url.get_secret_value())
        return URL.create(
            "postgresql+psycopg",
            username=self.postgres_user,
            password=self.postgres_password.get_secret_value() if self.postgres_password else None,
            host=self.postgres_host,
            port=self.postgres_port,
            database=self.postgres_db,
        )
