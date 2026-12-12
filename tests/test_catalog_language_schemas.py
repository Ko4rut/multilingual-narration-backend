import pytest
from pydantic import ValidationError

from app.domains.catalog.schemas import LanguageCreate, LanguageUpdate


@pytest.mark.parametrize(
    ("schema", "fields"),
    [
        (LanguageCreate, {"language_code": "de", "language_status": "SUPPORTED"}),
        (LanguageUpdate, {}),
    ],
)
def test_language_name_length_is_checked_after_trimming(schema, fields):
    name = "a" * 100
    assert schema(language_name=f" {name} ", **fields).language_name == name

    with pytest.raises(ValidationError):
        schema(language_name=f" {name}a ", **fields)


@pytest.mark.parametrize("code", ["ger", "deu", "fre", "fra", "chi", "zho"])
def test_language_create_accepts_iso_639_2_bibliographic_and_terminology_codes(code):
    payload = LanguageCreate(
        language_code=code,
        language_name="Test language",
        language_status="SUPPORTED",
    )
    assert payload.language_code == code


@pytest.mark.parametrize("code", ["cmn", "yue"])
def test_language_create_rejects_codes_only_in_iso_639_3(code):
    with pytest.raises(ValidationError):
        LanguageCreate(
            language_code=code,
            language_name="Test language",
            language_status="SUPPORTED",
        )
