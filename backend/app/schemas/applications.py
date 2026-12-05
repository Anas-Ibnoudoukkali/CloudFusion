import re
from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models.status import Provider

REPOSITORY = re.compile(r"https://github\.com/[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_][A-Za-z0-9_.-]*")
BRANCH = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_./-]*")
PATH_COMPONENT = re.compile(r"[A-Za-z0-9_.-]+")


def safe_path(path: str) -> bool:
    return all(
        component not in {".", "..", ".git"} and PATH_COMPONENT.fullmatch(component) is not None
        for component in path.split("/")
    )


def cpu_millicores(value: str) -> int:
    if not re.fullmatch(r"[1-9][0-9]{0,3}m?", value):
        raise ValueError("Use whole cores or millicores, such as 1 or 250m")
    return int(value[:-1]) if value.endswith("m") else int(value) * 1000


def memory_mebibytes(value: str) -> int:
    if not re.fullmatch(r"[1-9][0-9]{0,3}(Mi|Gi)", value):
        raise ValueError("Use Mi or Gi, such as 256Mi or 1Gi")
    size = int(value[:-2])
    return size * 1024 if value.endswith("Gi") else size


class Resources(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cpu_request: str = "100m"
    cpu_limit: str = "500m"
    memory_request: str = "64Mi"
    memory_limit: str = "256Mi"

    @model_validator(mode="after")
    def validate_quantities(self):
        request_cpu = cpu_millicores(self.cpu_request)
        limit_cpu = cpu_millicores(self.cpu_limit)
        if not 1 <= request_cpu <= limit_cpu <= 4000:
            raise ValueError("CPU requests must be within the limit, up to 4 cores")

        request_memory = memory_mebibytes(self.memory_request)
        limit_memory = memory_mebibytes(self.memory_limit)
        if not 16 <= request_memory <= limit_memory <= 8192:
            raise ValueError("Memory requests must be within the limit, from 16Mi to 8Gi")
        return self


class PerformanceTest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    endpoint: str = Field("/", max_length=256)
    concurrent_users: int = Field(10, strict=True, ge=1, le=200)
    duration_seconds: int = Field(30, strict=True, ge=1, le=600)
    max_p95_latency_ms: int = Field(500, strict=True, ge=1, le=60_000)
    max_error_rate: float = Field(0.01, strict=True, ge=0, le=1, allow_inf_nan=False)

    @field_validator("endpoint")
    @classmethod
    def validate_endpoint(cls, value: str) -> str:
        return validate_endpoint_path(value)


def validate_endpoint_path(value: str) -> str:
    if value != "/" and not (value.startswith("/") and safe_path(value[1:])):
        raise ValueError("Use an absolute HTTP path on the application, without query parameters")
    return value


class ApplicationConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=100, pattern=r"^[A-Za-z0-9][A-Za-z0-9 ._-]*$")
    repository_url: str = Field(max_length=255)
    branch: str = Field("main", max_length=128)
    dockerfile_path: str = Field("Dockerfile", max_length=256)
    build_context: str = Field(".", max_length=256)
    port: int = Field(8080, strict=True, ge=1, le=65535)
    replicas: int = Field(1, strict=True, ge=1, le=10)
    resources: Resources = Field(default_factory=Resources)
    health_check_endpoint: str = Field("/health", max_length=256)
    target_providers: list[Provider] = Field(min_length=1, max_length=2)
    performance: PerformanceTest = Field(default_factory=PerformanceTest)

    @field_validator("repository_url")
    @classmethod
    def validate_repository(cls, value: str) -> str:
        if not REPOSITORY.fullmatch(value):
            raise ValueError("Use an HTTPS GitHub repository URL of the form https://github.com/owner/repo")
        return value

    @field_validator("branch")
    @classmethod
    def validate_branch(cls, value: str) -> str:
        if (
            not BRANCH.fullmatch(value)
            or ".." in value
            or value.endswith(".")
            or any(
                not part or part.startswith(".") or part.endswith(".lock")
                for part in value.split("/")
            )
        ):
            raise ValueError("Use a valid Git branch name")
        return value

    @field_validator("dockerfile_path")
    @classmethod
    def validate_dockerfile(cls, value: str) -> str:
        if not safe_path(value):
            raise ValueError("Use a repository-relative Dockerfile path without traversal")
        return value

    @field_validator("build_context")
    @classmethod
    def validate_build_context(cls, value: str) -> str:
        if value != "." and not safe_path(value):
            raise ValueError("Use a repository-relative build context without traversal")
        return value

    @field_validator("health_check_endpoint")
    @classmethod
    def validate_health_check(cls, value: str) -> str:
        return validate_endpoint_path(value)

    @field_validator("target_providers")
    @classmethod
    def validate_providers(cls, value: list[Provider]) -> list[Provider]:
        if len(value) != len(set(value)):
            raise ValueError("Cloud providers must be unique")
        return value


class ApplicationRead(ApplicationConfig):
    id: UUID
    created_at: datetime
    updated_at: datetime
