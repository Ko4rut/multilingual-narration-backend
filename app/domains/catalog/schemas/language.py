from typing import Annotated, Self

from pydantic import (
    BaseModel, BeforeValidator, ConfigDict, Field, field_validator, model_validator,
)

from app.domains.catalog.models.language import LanguageStatus
from app.domains.catalog.utils import (
    normalize_language_code,
    normalize_language_name,
)


def _normalize_language_name_input(value: object) -> object:
    if isinstance(value, str):
        return normalize_language_name(value)
    return value


LanguageName = Annotated[
    str, BeforeValidator(_normalize_language_name_input), Field(max_length=100),
]


class LanguageRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    language_code: str
    language_name: str
    language_status: LanguageStatus


class LanguageCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    language_code: str = Field(max_length=10)
    language_name: LanguageName
    language_status: LanguageStatus

    _normalize_code = field_validator("language_code")(normalize_language_code)


class LanguageUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    language_name: LanguageName | None = None
    language_status: LanguageStatus | None = None

    @field_validator("language_name")
    @classmethod
    def validate_name(cls, value: str | None) -> str:
        if value is None:
            raise ValueError("language_name must not be null")
        return value

    @field_validator("language_status")
    @classmethod
    def validate_status(
        cls,
        value: LanguageStatus | None,
    ) -> LanguageStatus:
        if value is None:
            raise ValueError("language_status must not be null")
        return value

    @model_validator(mode="after")
    def require_change(self) -> Self:
        if not self.model_fields_set:
            raise ValueError("at least one field must be provided")
        return self
