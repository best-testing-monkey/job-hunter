import pytest

from webapp.redact import redact


@pytest.mark.parametrize("text", [
    "jan.devries+cv@example.co.uk",
    "+31 6 12345678",
    "+31(0)20-1234567",
    "06-12345678",
    "(020) 123 45 67",
    "0031 6 1234 5678",
    "https://www.linkedin.com/in/jan-de-vries-123",
    "github.com/jandevries",
])
def test_contact_details_are_removed(text):
    assert redact(f"Contact: {text}\n").split(": ", 1)[1].strip() in ("[email]", "[phone]", "[profile]")


@pytest.mark.parametrize("text", [
    "2018 - 2022",
    "01-2019 - 03-2021",
    "ISO 27001 and 9001",
    "budget of 1.000.000 euro",
    "version 0.12.3",
])
def test_dates_and_numbers_stay(text):
    assert redact(text) == text


def test_name_and_its_parts_are_removed():
    text = "Jan de Vries. JAN led the team of De Vries; the decision was made."
    assert redact(text, "Jan de Vries") == "[name]. [name] led the team of De [name]; the decision was made."
