import re
from pathlib import Path
from typing import Dict, List, Tuple

import yaml


APOSTROPHE_TRANSLATION = str.maketrans(
    {
        "\u2018": "'",
        "\u2019": "'",
        "\u201b": "'",
        "\u2032": "'",
        "`": "'",
        "´": "'",
    }
)

TURKISH_CHAR_TRANSLATION = str.maketrans(
    {
        "ç": "c",
        "Ç": "c",
        "ğ": "g",
        "Ğ": "g",
        "ı": "i",
        "I": "i",
        "İ": "i",
        "i": "i",
        "ö": "o",
        "Ö": "o",
        "ş": "s",
        "Ş": "s",
        "ü": "u",
        "Ü": "u",
    }
)


def load_mapping(mapping_path: Path) -> Dict[str, str]:
    if not mapping_path.exists():
        raise FileNotFoundError(f"map.yaml bulunamadı: {mapping_path}")
    with mapping_path.open("r", encoding="utf-8") as handle:
        data = yaml.safe_load(handle) or {}
    replacements = data.get("replacements")
    if not isinstance(replacements, dict):
        raise ValueError("map.yaml içinde 'replacements' sözlüğü bulunamadı.")
    cleaned: Dict[str, str] = {}
    for key, value in replacements.items():
        if key is None or value is None:
            continue
        src = str(key).strip()
        dst = str(value).strip()
        if src:
            cleaned[src] = dst
    return cleaned


def _sorted_mapping_items(mapping: Dict[str, str]) -> List[Tuple[str, str]]:
    return sorted(
        mapping.items(),
        key=lambda item: (
            len(item[0].split()),
            len(item[0]),
        ),
        reverse=True,
    )


def apply_mapping(text: str, mapping: Dict[str, str]) -> str:
    if text is None:
        return ""
    text = str(text)
    if not text or not mapping:
        return text

    ordered_items = _sorted_mapping_items(mapping)
    patterns: List[str] = []
    replacements_by_group: Dict[str, str] = {}

    for idx, (source, target) in enumerate(ordered_items):
        # Tek pass replacement için tüm key'leri tek regex içinde birleştiriyoruz.
        phrase_pattern = re.escape(source).replace(r"\ ", r"\s+")
        # Substring replacement'i engellemek için kelime/phrase boundary uygula.
        pattern = rf"(?<!\w){phrase_pattern}(?!\w)"
        group_name = f"m{idx}"
        patterns.append(f"(?P<{group_name}>{pattern})")
        replacements_by_group[group_name] = target

    combined = re.compile("|".join(patterns), flags=re.IGNORECASE)

    def replace_match(match: re.Match[str]) -> str:
        return replacements_by_group[match.lastgroup]  # type: ignore[index]

    return combined.sub(replace_match, text)


def normalize_turkish_text(text: str) -> str:
    if text is None:
        return ""
    value = str(text)
    if not value:
        return ""

    value = value.translate(APOSTROPHE_TRANSLATION)
    value = value.replace("(", " ").replace(")", " ").replace("[", " ").replace("]", " ")
    value = re.sub(r"\+", " plus ", value)
    value = re.sub(r"(?<=\d),(?=\d)", ".", value)
    value = re.sub(r"(?<=\d)\s*[xX]\s*(?=\d)", "x", value)
    value = re.sub(r"\b(ip)\s+(\d+[a-zA-Z]*)\b", r"\1\2", value, flags=re.IGNORECASE)
    value = re.sub(r"\b(cat)\s+(\d+[a-zA-Z]*)\b", r"\1\2", value, flags=re.IGNORECASE)
    value = re.sub(r"\b(\d+(?:\.\d+)?)\s*(mt|m|metre)\.?\b", r"\1m", value, flags=re.IGNORECASE)
    value = re.sub(r"\b(\d+x\d+)\s*a\b", r"\1a", value, flags=re.IGNORECASE)

    value = value.translate(TURKISH_CHAR_TRANSLATION).lower()
    value = value.replace("'", "")
    value = re.sub(r"[^0-9a-z\.\s]", " ", value)
    value = re.sub(r"(?<=\d)m\.(?=\s|$)", "m", value)
    value = re.sub(r"\s+", " ", value).strip()
    return value


def normalize_product_name(text: str, mapping: Dict[str, str]) -> str:
    mapped = apply_mapping(text, mapping)
    return normalize_turkish_text(mapped)
