from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field


@dataclass
class LoreClaim:
    text: str
    classification: str
    matched_lore_ids: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class LoreVerification:
    claims: list[LoreClaim] = field(default_factory=list)
    unsupported_as_confirmed: bool = False

    def to_dict(self) -> dict:
        return {"claims": [claim.to_dict() for claim in self.claims], "unsupported_as_confirmed": self.unsupported_as_confirmed}


def verify_lore_claims(text: str, lore_entries: list[dict], *, mode: str) -> LoreVerification:
    if mode != "lore":
        return LoreVerification()
    claims = [_clean_claim(part) for part in re.split(r"(?<=[.!?])\s+", text.strip()) if _looks_factual(part)]
    verified: list[LoreClaim] = []
    unsupported_as_confirmed = False
    for claim in claims:
        classification, ids = _classify_claim(claim, lore_entries)
        if classification == "unsupported" and _sounds_confirmed(claim):
            unsupported_as_confirmed = True
        verified.append(LoreClaim(claim, classification, ids))
    return LoreVerification(verified, unsupported_as_confirmed)


def lore_repair_instruction() -> str:
    return (
        "Repair lore handling. Separate confirmed information from suggestion, fan theory, speculation, or roleplay invention. "
        "Do not present unsupported claims as canon. Use wording such as 'That appears confirmed', 'That is suggested but not certain', "
        "'That is a fan theory', or 'For this roleplay, we could imagine...'."
    )


def _looks_factual(sentence: str) -> bool:
    lower = sentence.lower()
    return any(term in lower for term in ["canon", "confirmed", "harbinger", "fatui", "source", "theory", "is ", "are ", "was ", "were "])


def _clean_claim(sentence: str) -> str:
    return re.sub(r"\s+", " ", sentence.strip())


def _classify_claim(claim: str, entries: list[dict]) -> tuple[str, list[str]]:
    claim_terms = _terms(claim)
    if not claim_terms:
        return "unsupported", []
    matches = []
    best_level = "unsupported"
    for entry in entries:
        entry_terms = _terms(f"{entry.get('title', '')} {entry.get('content', '')} {' '.join(entry.get('keywords', []))}")
        overlap = claim_terms & entry_terms
        if len(overlap) >= 2:
            matches.append(str(entry.get("id", entry.get("title", "lore"))))
            level = entry.get("canon_level", "uncertain")
            if level in {"canonical", "canonical_summary"}:
                best_level = "supported"
            elif level == "uncertain" and best_level != "supported":
                best_level = "reasonable_inference"
            elif level == "speculation" and best_level not in {"supported", "reasonable_inference"}:
                best_level = "speculation"
            elif level == "original_roleplay" and best_level == "unsupported":
                best_level = "roleplay_invention"
    return best_level, matches


def _sounds_confirmed(claim: str) -> bool:
    lower = claim.lower()
    if any(
        phrase in lower
        for phrase in [
            "uncertain",
            "not certain",
            "not sure",
            "seems",
            "appears",
            "suggests",
            "suggested",
            "for this roleplay",
            "we could imagine",
            "fan theory",
            "speculation",
        ]
    ):
        return False
    if any(phrase in lower for phrase in ["definitely", "confirmed", "canon", "it is true", "the fact is"]):
        return True
    lore_entities = {
        "columbina",
        "damselette",
        "kuutar",
        "hyposelenia",
        "fatui",
        "harbinger",
        "sandrone",
        "arlecchino",
        "childe",
        "tartaglia",
        "traveler",
        "frostmoon",
        "kuuhenki",
        "kuuvahki",
        "silvermoon",
        "nod-krai",
    }
    terms = _terms(lower)
    return bool(terms & lore_entities) and bool(re.search(r"\b(is|are|was|were|has|have|left|joined|became|comes from)\b", lower))


def _terms(text: str) -> set[str]:
    return {term for term in re.findall(r"[a-z0-9_'-]+", text.lower()) if len(term) > 3}
