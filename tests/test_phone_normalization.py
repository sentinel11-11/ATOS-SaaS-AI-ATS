import pytest

from ats.schemas import phone_from_import


@pytest.mark.parametrize(
    "value",
    ["9990000101", "999 000-01-01", " 999 (000) 01-01 ", "'9990000101"],
)
def test_countryless_russian_mobile_matches_widget(value):
    assert phone_from_import(value) == "+79990000101"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("+7 (999) 000-01-01", "+79990000101"),
        ("79990000101", "+79990000101"),
        ("8 (999) 000-01-01", "+79990000101"),
        ("+9771234567", "+9771234567"),
        ("+44 20 7946 0123", "+442079460123"),
    ],
)
def test_existing_international_and_prefixed_formats_are_preserved(value, expected):
    assert phone_from_import(value) == expected


@pytest.mark.parametrize("value", ["call 9990000101", "=9990000101", "9990000101 ext 42"])
def test_phone_normalization_does_not_salvage_digits_from_text(value):
    with pytest.raises(ValueError):
        phone_from_import(value)
