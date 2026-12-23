"""Remove contact details from resume text before an agent's model sees it.

A filter, not a guarantee: addresses, nicknames or employer history can still
identify a person.
"""

import re

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_PROFILE = re.compile(
    r"(?:https?://)?(?:www\.)?(?:linkedin\.com/in|github\.com|gitlab\.com)/[^\s)\]>|]+",
    re.IGNORECASE,
)
# Starts like a phone number (+31, 0031, 06, (020)), then digits with separators.
_PHONE = re.compile(r"(?<![\w.,/-])(?:\+|\(\+?|\(?0)[\d \t().-]{6,}\d(?![\w])")
_DATE = re.compile(r"(?<!\d)\d{1,2}[-./](?:19|20)\d\d(?!\d)")


def _phone(match: re.Match) -> str:
    text = match.group(0)
    if sum(c.isdigit() for c in text) < 9 or _DATE.search(text):
        return text
    return "[phone]"


def _stored_phone(phone: str | None) -> re.Pattern | None:
    """The stored number however it is written: with or without country code,
    spaces or dashes. Its last eight digits identify it."""
    digits = re.sub(r"\D", "", phone or "")
    if len(digits) < 6:
        return None
    body = r"[ \t().-]*".join(digits[-8:])
    return re.compile(rf"(?<![\d+])\(?\+?(?:\d[ \t().-]*){{0,6}}?{body}(?!\d)")


def redact(text: str, person_name: str | None = None, email: str | None = None,
           phone: str | None = None) -> str:
    text = text or ""
    if (email or "").strip():
        text = re.sub(re.escape(email.strip()), "[email]", text, flags=re.IGNORECASE)
    if stored := _stored_phone(phone):
        text = stored.sub("[phone]", text)
    text = _EMAIL.sub("[email]", text)
    text = _PROFILE.sub("[profile]", text)
    text = _PHONE.sub(_phone, text)
    name = (person_name or "").strip()
    if name:
        # The whole name first, then each part; very short parts ("de", "J.")
        # would blank ordinary words.
        parts = [name] + [p for p in name.split() if len(p.strip(".")) >= 3 and not p.islower()]
        for part in parts:
            text = re.sub(rf"(?<!\w){re.escape(part)}(?!\w)", "[name]", text, flags=re.IGNORECASE)
    return text
