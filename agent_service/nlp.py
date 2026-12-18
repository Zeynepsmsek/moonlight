from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Optional

import httpx

from agent_service.config import get_gemini_api_key, get_openai_api_key


@dataclass
class ParsedIntent:
    kaynak_id: Optional[str]
    kaynak_ad: Optional[str]
    saat: str
    arac: str
    yontem: str  # "kural_tabanli", "gemini", "openai"
    saat_varsayilan: bool = False
    arac_varsayilan: bool = False


def turkish_lower(text: str) -> str:
    return text.replace("İ", "i").replace("I", "ı").lower()


def ascii_fold(text: str) -> str:
    return turkish_lower(text).translate(str.maketrans("çğıöşü", "cgiosu"))


def _softened_stems(folded_name: str) -> list[str]:
    """Generate consonant-softened variants for Turkish nouns (e.g. ovacik -> ovacig)."""
    variants = [folded_name]
    if folded_name.endswith("k"):
        variants.append(folded_name[:-1] + "g")
    elif folded_name.endswith("p"):
        variants.append(folded_name[:-1] + "b")
    elif folded_name.endswith("t"):
        variants.append(folded_name[:-1] + "d")
    elif folded_name.endswith("c"):
        variants.append(folded_name)
    return variants


_TR_SUFFIX_PATTERN = (
    r"(?:['’]?(?:ndan|nden|dan|den|tan|ten|nda|nde|da|de|ta|te|"
    r"ya|ye|na|ne|nin|nun|in|un|a|e|i|u|li|lu|lar|ler))?"
)


def _match_settlement(soru: str, settlements: list[dict[str, Any]]) -> Optional[dict[str, Any]]:
    folded = ascii_fold(soru)
    upper = soru.upper()

    # 1. Explicit settlement IDs (K01..K16, TAT, AHL, ADC, HIZ, MUT, GUR)
    for s in sorted(settlements, key=lambda item: len(item["id"]), reverse=True):
        sid = str(s["id"]).upper()
        if sid == "M":
            continue
        if re.search(rf"(?<![A-Z0-9]){re.escape(sid)}(?:['’]?[A-ZÇĞİÖŞÜ]+)?(?![A-Z0-9])", upper):
            return s

    # 2. Settlement names (longest first, suffix- and diacritic-insensitive)
    for s in sorted(settlements, key=lambda item: len(str(item["ad"])), reverse=True):
        folded_name = ascii_fold(str(s["ad"]))
        for stem in _softened_stems(folded_name):
            pattern = rf"(?<![a-z0-9]){re.escape(stem)}{_TR_SUFFIX_PATTERN}(?![a-z0-9])"
            if re.search(pattern, folded):
                return s

    # 3. Special aliases for Bitlis Merkez (id="M")
    merkez = next((s for s in settlements if s["id"] == "M"), None)
    if merkez is not None:
        for alias in ("bitlis merkez", "bitlis", "merkez"):
            pattern = rf"(?<![a-z0-9]){re.escape(alias)}{_TR_SUFFIX_PATTERN}(?![a-z0-9])"
            if re.search(pattern, folded):
                return merkez

    return None


def _extract_hour(soru: str) -> tuple[str, bool]:
    """Extract hour as 'HH:00' from Turkish natural language. Returns (saat, is_default)."""
    folded = ascii_fold(soru)
    # Mask vehicle notations and settlement/road IDs so their digits aren't misread as hours
    cleaned = re.sub(r"\b4\s*[x×]\s*4\b", " ", folded)
    cleaned = re.sub(r"\b[ky]\d{1,2}\b", " ", cleaned)

    # 1. Explicit HH:MM or HH.MM
    m = re.search(r"(?<!\d)(\d{1,2})\s*[:.]\s*([0-5]\d)(?!\d)", cleaned)
    if m:
        h = int(m.group(1))
        if 0 <= h <= 23:
            return f"{h:02d}:00", False

    # 2. "gece yarısı"
    if re.search(r"\bgece\s+yarisi\b", cleaned):
        return "00:00", False

    # 3. Period + number ("gece 1", "sabah 7", "akşam 8", "öğleden sonra 3", "öğlen 12")
    m = re.search(
        r"\b(gece|sabah|oglen|ogle|aksam|ogleden\s+sonra)\s+(?:saat\s+)?(\d{1,2})\b",
        cleaned,
    )
    if m:
        period = m.group(1).strip()
        h = int(m.group(2))
        if period == "gece":
            if h == 12:
                h = 0
            elif 9 <= h <= 11:
                h += 12
        elif period in ("aksam", "ogleden sonra"):
            if 1 <= h <= 11:
                h += 12
        if 0 <= h <= 23:
            return f"{h:02d}:00", False

    if re.search(r"\b(oglen|ogle)\b", cleaned):
        return "12:00", False

    # 4. "saat 10" / "saat 7'de"
    m = re.search(r"\bsaat\s+(\d{1,2})\b", cleaned)
    if m:
        h = int(m.group(1))
        if 0 <= h <= 23:
            return f"{h:02d}:00", False

    # 5. Number with Turkish locative suffix ("10'da", "7'de", "15'te")
    m = re.search(r"(?<!\d)(\d{1,2})\s*(?:['’])?\s*(?:de|da|te|ta)\b", cleaned)
    if m:
        h = int(m.group(1))
        if 0 <= h <= 23:
            return f"{h:02d}:00", False

    # 6. Standalone hour token when question is compact (e.g. "K06 10 ambulans")
    m = re.search(r"(?<!\d)(\d{1,2})(?!\d)", cleaned)
    if m:
        h = int(m.group(1))
        if 0 <= h <= 23:
            return f"{h:02d}:00", False

    return "07:00", True


def _extract_vehicle(soru: str) -> tuple[str, bool]:
    """Extract vehicle type ('4x4' or 'standart'). Returns (arac, is_default)."""
    folded = ascii_fold(soru)

    four_by_four_patterns = (
        r"\bambulans",
        r"\b4\s*[x×]\s*4\b",
        r"\barazi\b",
        r"\b4\s*ceker\b",
        r"\bdort\s*ceker\b",
        r"\bjeep\b",
        r"\bcip\b",
        r"\boff[\s-]?road\b",
        r"\bkurtarma\b",
        r"\bpaletli\b",
    )
    standart_patterns = (
        r"\bstandart\b",
        r"\bnormal\b",
        r"\bbinek\b",
        r"\botomobil\b",
        r"\bsedan\b",
        r"\btaksi\b",
        r"\bhususi\b",
        r"\baraba\b",
    )

    if any(re.search(pat, folded) for pat in four_by_four_patterns):
        return "4x4", False
    if any(re.search(pat, folded) for pat in standart_patterns):
        return "standart", False
    return "standart", True


def parse_question_rule_based(soru: str, settlements: list[dict[str, Any]]) -> ParsedIntent:
    """100% deterministic Turkish natural-language parser (zero external dependencies)."""
    matched = _match_settlement(soru, settlements)
    saat, saat_default = _extract_hour(soru)
    arac, arac_default = _extract_vehicle(soru)
    return ParsedIntent(
        kaynak_id=matched["id"] if matched else None,
        kaynak_ad=matched["ad"] if matched else None,
        saat=saat,
        arac=arac,
        yontem="kural_tabanli",
        saat_varsayilan=saat_default,
        arac_varsayilan=arac_default,
    )


def _normalize_hour_str(raw: Any) -> Optional[str]:
    if raw is None:
        return None
    text = str(raw).strip()
    m = re.match(r"^(\d{1,2})(?::00)?$", text)
    if not m:
        return None
    h = int(m.group(1))
    if 0 <= h <= 23:
        return f"{h:02d}:00"
    return None


def _extract_json_object(text: str) -> Optional[dict[str, Any]]:
    text = text.strip()
    match = re.search(r"\{.*\}", text, flags=re.DOTALL)
    if not match:
        return None
    try:
        parsed = json.loads(match.group(0))
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        return None


async def _try_llm_parse(
    soru: str,
    settlements: list[dict[str, Any]],
) -> Optional[ParsedIntent]:
    """Optional LLM intent extractor when GEMINI_API_KEY or OPENAI_API_KEY is set.

    Strictly extracts only (kaynak_id, saat, arac). Never generates risk scores or costs.
    Falls back cleanly to the rule-based parser on any error or invalid field.
    """
    gemini_key = get_gemini_api_key()
    openai_key = get_openai_api_key()
    if not gemini_key and not openai_key:
        return None

    settlement_lines = "\n".join(
        f"- {s['id']}: {s['ad']} ({s['ilce']})" for s in settlements
    )
    prompt = (
        "Aşağıdaki Türkçe sorudan yalnızca başlangıç yerleşim ID'sini (kaynak_id), "
        "saati (HH:00 formatında, 00:00-23:00) ve araç tipini ('4x4' veya 'standart'; "
        "ambulans/arazi -> '4x4', normal/binek/standart -> 'standart') çıkar.\n"
        "Sadece geçerli JSON döndür: {\"kaynak_id\": \"...\", \"saat\": \"HH:00\", \"arac\": \"4x4\"}\n\n"
        f"Yerleşimler:\n{settlement_lines}\n\n"
        f"Soru: {soru}"
    )

    by_id = {str(s["id"]).upper(): s for s in settlements}

    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            raw_text = ""
            provider = ""

            if gemini_key:
                provider = "gemini"
                url = (
                    "https://generativelanguage.googleapis.com/v1beta/models/"
                    f"gemini-2.0-flash:generateContent?key={gemini_key}"
                )
                resp = await client.post(
                    url,
                    json={"contents": [{"parts": [{"text": prompt}]}]},
                )
                if resp.status_code == 200:
                    data = resp.json()
                    candidates = data.get("candidates") or []
                    if candidates:
                        parts = candidates[0].get("content", {}).get("parts") or []
                        if parts:
                            raw_text = str(parts[0].get("text", ""))
            elif openai_key:
                provider = "openai"
                resp = await client.post(
                    "https://api.openai.com/v1/chat/completions",
                    headers={"Authorization": f"Bearer {openai_key}"},
                    json={
                        "model": "gpt-4o-mini",
                        "messages": [{"role": "user", "content": prompt}],
                        "temperature": 0,
                    },
                )
                if resp.status_code == 200:
                    data = resp.json()
                    choices = data.get("choices") or []
                    if choices:
                        raw_text = str(choices[0].get("message", {}).get("content", ""))

            obj = _extract_json_object(raw_text)
            if not obj:
                return None

            kaynak_raw = str(obj.get("kaynak_id") or "").strip().upper()
            matched = by_id.get(kaynak_raw)
            saat_norm = _normalize_hour_str(obj.get("saat"))
            arac_norm = str(obj.get("arac") or "").strip().lower()
            if not matched or not saat_norm or arac_norm not in ("standart", "4x4"):
                return None

            return ParsedIntent(
                kaynak_id=matched["id"],
                kaynak_ad=matched["ad"],
                saat=saat_norm,
                arac=arac_norm,
                yontem=provider,
            )
    except Exception:
        return None


async def parse_question(soru: str, settlements: list[dict[str, Any]]) -> ParsedIntent:
    """Resolve user intent via optional LLM (if configured) with 100% rule-based fallback."""
    llm_result = await _try_llm_parse(soru, settlements)
    if llm_result is not None:
        return llm_result
    return parse_question_rule_based(soru, settlements)
