
import re


# ---------------- REGEX ----------------

# Standard patterns (with colon/space)
NAME_REGEX = re.compile(r"Name\s*[: ]\s*([A-Za-z .\-']+)", re.IGNORECASE)

# Relation regex - handles both "FatherName:" and "Other:" formats
RELATION_REGEX = re.compile(
    r"(Husband|Father|Mother|Guardian|Other)\s*'?s?\s*(?:Name)?\s*[: ]\s*([A-Za-z .\-']+)",
    re.IGNORECASE
)

GENDER_REGEX = re.compile(r"Gender\s*[: ]?\s*(Male|Female|M|F|Transgender|Trans)", re.IGNORECASE)
AGE_REGEX = re.compile(r"Age\s*[: ]?\s*(\d{1,3})")

# Serial number patterns
SERIAL_REGEX = re.compile(r"^(\d{1,4})$")  # Standalone digits
SERIAL_INLINE_REGEX = re.compile(r"^\s*(\d{1,4})\s+[A-Z]{3}\d")  # Serial before EPIC

# EPIC ID patterns
EPIC_REGEX = re.compile(r"\b([A-Z]{3}\d{7})\b")  # Standard ABC1234567 format

# Enhanced patterns for merged text (no space/colon between label and value)
# Handles cases like "NameJAYANTH", "NameVijaya-", "FatherNamemohan", "Age54Gender"
NAME_MERGED_REGEX = re.compile(
    r"Name([A-Za-z][A-Za-z .\-']+?)(?=\s*(?:Father|Mother|Husband|Guardian|Other|House|Photo|Age|Gender|$))",
    re.IGNORECASE
)
RELATION_MERGED_REGEX = re.compile(
    r"(Husband|Father|Mother|Guardian|Other)'?s?\s*Name([A-Za-z][A-Za-z .\-']+?)(?=\s*(?:House|Photo|Age|Gender|Name|$))",
    re.IGNORECASE
)
AGE_MERGED_REGEX = re.compile(
    r"Age(\d{1,3})(?=\s*(?:Gender|Photo|House|Name|$))",
    re.IGNORECASE
)
GENDER_MERGED_REGEX = re.compile(
    r"Gender(Male|Female|M|F)(?=\s*(?:Photo|Available|House|Age|Name|$))",
    re.IGNORECASE
)

RELATION_WORDS = {"husband", "father", "mother", "guardian", "other", "name"}



# ---------------- HELPERS ----------------
def clean_text(txt: str) -> str:
    """
    Clean extracted text by removing trailing special characters and extra whitespace.

    Handles:
    - Trailing hyphens: "Vijaya-" → "Vijaya"
    - Multiple spaces → single space
    - Leading/trailing whitespace
    """
    # Remove trailing hyphens and colons
    txt = re.sub(r"[-:]+$", "", txt)
    # Remove leading hyphens and colons
    txt = re.sub(r"^[-:]+", "", txt)
    # Normalize multiple spaces to single space
    txt = re.sub(r"\s+", " ", txt)
    # Strip leading/trailing whitespace
    return txt.strip()


def clean_merged_text(lines: list) -> list:
    """
    Pre-process lines to fix merged text fields before extraction.

    Handles all merged field cases:
    - "NameJAYANTH NAIDU" → "Name: JAYANTH NAIDU"
    - "NameVijaya-" → "Name: Vijaya-"
    - "FatherNameMOHAN" → "FatherName: MOHAN"
    - "FatherNamemohan" → "FatherName: mohan"
    - "OtherNameRaja" → "OtherName: Raja"
    - "Age54Gender" → "Age: 54 Gender"
    - "GenderFemale" → "Gender: Female"
    - "Age:54GenderFemale" → "Age: 54 Gender: Female"

    Args:
        lines: List of OCR line dictionaries with 'text' field.

    Returns:
        List of lines with cleaned text fields.
    """
    cleaned_lines = []

    for line in lines:
        txt = line["text"]

        # Fix merged Name field: "NameVijaya" or "NameJAYANTH" → "Name: Vijaya"
        if re.search(r"Name[A-Za-z]", txt):
            txt = re.sub(
                r"\bName([A-Za-z][A-Za-z .\-']+?)(?=\s*(?:Father|Mother|Husband|Guardian|Other|House|Photo|Age|Gender|$))",
                r"Name: \1",
                txt,
                flags=re.IGNORECASE
            )

        # Fix merged relation fields: "FatherNamemohan", "OtherNameRaja" → "FatherName: mohan"
        if re.search(r"(Father|Mother|Husband|Guardian|Other)'?s?\s*Name[A-Za-z]", txt, re.IGNORECASE):
            txt = re.sub(
                r"\b(Father|Mother|Husband|Guardian|Other)'?s?\s*Name([A-Za-z][A-Za-z .\-']+?)(?=\s*(?:House|Photo|Age|Gender|Name|$))",
                r"\1Name: \2",
                txt,
                flags=re.IGNORECASE
            )

        # Fix merged Age field: "Age54Gender" → "Age: 54 Gender"
        if re.search(r"Age\d", txt, re.IGNORECASE):
            txt = re.sub(
                r"\bAge(\d{1,3})(?=\s*(?:Gender|Photo|House|Name|Available|$))",
                r"Age: \1 ",
                txt,
                flags=re.IGNORECASE
            )

        # Fix merged Gender field: "GenderFemale", "GenderMale" → "Gender: Female"
        if re.search(r"Gender(Male|Female|M|F)", txt, re.IGNORECASE):
            txt = re.sub(
                r"\bGender(Male|Female|M|F)(?=\s*(?:Photo|Available|House|Age|Name|$))",
                r"Gender: \1 ",
                txt,
                flags=re.IGNORECASE
            )

        # Create cleaned line
        cleaned_line = line.copy()
        cleaned_line["text"] = txt
        cleaned_lines.append(cleaned_line)

    return cleaned_lines


def extract_name(lines):
    """
    Extract voter name from OCR lines.

    Tries multiple strategies:
    1. Standard format: "Name: JOHN DOE"
    2. Merged format: "NameJOHN DOE" (after cleaning)

    Args:
        lines: List of OCR line dictionaries.

    Returns:
        Extracted name string or None.
    """
    # First try with cleaned lines
    cleaned_lines = clean_merged_text(lines)

    for l in cleaned_lines:
        txt = l["text"]

        if "name" in txt.lower() and not any(
            r in txt.lower() for r in ["father", "husband", "mother", "guardian"]
        ):
            # Try standard regex (with colon/space)
            m = NAME_REGEX.search(txt)
            if m:
                return clean_text(m.group(1))

            # Try merged regex (no colon/space)
            m = NAME_MERGED_REGEX.search(txt)
            if m:
                return clean_text(m.group(1))

    return None


def extract_relation(lines):
    """
    Extract relation type and name from OCR lines.

    Tries multiple strategies:
    1. Standard format: "FatherName: MOHAN"
    2. Merged format: "FatherNameMOHAN" (after cleaning)

    Args:
        lines: List of OCR line dictionaries.

    Returns:
        Dictionary with 'type' and 'name' keys.
    """
    # First try with cleaned lines
    cleaned_lines = clean_merged_text(lines)

    for l in cleaned_lines:
        txt = l["text"]

        # Try standard regex (with colon/space)
        m = RELATION_REGEX.search(txt)
        if m:
            return {
                "type": m.group(1).title(),
                "name": clean_text(m.group(2))
            }

        # Try merged regex (no colon/space)
        m = RELATION_MERGED_REGEX.search(txt)
        if m:
            return {
                "type": m.group(1).title(),
                "name": clean_text(m.group(2))
            }

    return {"type": None, "name": None}

def extract_gender(lines):
    """
    Extract gender from OCR lines.

    Handles:
    - Standard: "Gender: Female"
    - Merged: "GenderFemale"
    - Abbreviations: "M", "F"

    Args:
        lines: List of OCR line dictionaries.

    Returns:
        Gender string or None.
    """
    cleaned_lines = clean_merged_text(lines)

    for l in cleaned_lines:
        txt = l["text"]

        # Try standard regex
        m = GENDER_REGEX.search(txt)
        if m:
            gender = m.group(1).upper()
            # Normalize abbreviations
            if gender == "M":
                return "Male"
            elif gender == "F":
                return "Female"
            elif gender in ["TRANSGENDER", "TRANS"]:
                return "Transgender"
            else:
                return gender.title()

        # Try merged regex
        m = GENDER_MERGED_REGEX.search(txt)
        if m:
            gender = m.group(1).upper()
            if gender == "M":
                return "Male"
            elif gender == "F":
                return "Female"
            else:
                return gender.title()

    return None


def extract_age(lines):
    """
    Extract age from OCR lines.

    Handles:
    - Standard: "Age: 54"
    - Merged: "Age54Gender"
    - Inline: "Photo Age:25Gender"

    Args:
        lines: List of OCR line dictionaries.

    Returns:
        Age integer or None.
    """
    cleaned_lines = clean_merged_text(lines)

    for l in cleaned_lines:
        txt = l["text"]

        # Try standard regex
        m = AGE_REGEX.search(txt)
        if m:
            return int(m.group(1))

        # Try merged regex
        m = AGE_MERGED_REGEX.search(txt)
        if m:
            return int(m.group(1))

    return None


def extract_serial(lines):
    """
    Extract serial number from OCR lines.

    Handles:
    - Standalone digits: "157"
    - Inline: "157 AYR1883800"

    Args:
        lines: List of OCR line dictionaries.

    Returns:
        Serial number string or None.
    """
    for l in lines:
        txt = l["text"].strip()

        # Try standalone digits
        if txt.isdigit() and 1 <= len(txt) <= 4:
            return txt

        # Try inline pattern (serial before EPIC)
        m = SERIAL_INLINE_REGEX.match(txt)
        if m:
            return m.group(1)

        # Try simple pattern at start of line
        m = re.match(r"^(\d{1,4})\s+", txt)
        if m:
            return m.group(1)

    return None


def extract_epic(lines):
    """
    Extract EPIC (Voter ID) from OCR lines.

    Handles:
    - Standard format: "AYR1883800" (3 letters + 7 digits)
    - Inline: "157 AYR1883800 Name..."

    Args:
        lines: List of OCR line dictionaries.

    Returns:
        EPIC ID string or None.
    """
    for l in lines:
        txt = l["text"]

        # Try exact match (standalone)
        if re.fullmatch(r"[A-Z]{3}\d{7}", txt):
            return txt

        # Try pattern match (inline)
        m = EPIC_REGEX.search(txt)
        if m:
            return m.group(1)

    return None