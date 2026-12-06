"""IEEE MAC OUI prefixes registered to Nest Labs, Dropcam, and Google LLC."""

from __future__ import annotations

# Key Nest Labs & Google hardware OUI prefixes (uppercase colon-delimited first 3 octets)
GOOGLE_NEST_OUIS: dict[str, str] = {
    # Nest Labs / Dropcam primary allocations
    "18:B4:30": "Nest Labs Inc.",
    "64:16:66": "Nest Labs Inc.",
    "D8:EB:46": "Google / Nest",
    "30:8C:FB": "Dropcam / Nest Cam",
    # Google LLC hardware (Nest Cam 2021+, Nest Doorbell, Nest Hub Max, Google Home)
    "00:1A:11": "Google, Inc.",
    "08:9E:08": "Google, Inc.",
    "14:C1:4E": "Google, Inc.",
    "1C:F2:9A": "Google, Inc.",
    "20:DF:B9": "Google, Inc.",
    "30:FD:38": "Google, Inc.",
    "38:8B:59": "Google, Inc.",
    "3C:5A:B4": "Google, Inc.",
    "44:07:0B": "Google, Inc.",
    "48:A4:93": "Google, Inc.",
    "48:D6:D5": "Google, Inc.",
    "54:60:09": "Google, Inc.",
    "58:CB:52": "Google, Inc.",
    "6C:AD:F8": "Google, Inc.",
    "70:3A:CB": "Google, Inc.",
    "74:E5:F9": "Google, Inc.",
    "7C:D9:5C": "Google, Inc.",
    "88:3D:24": "Google, Inc.",
    "94:95:A0": "Google, Inc.",
    "94:EB:2C": "Google, Inc.",
    "98:D2:93": "Google, Inc.",
    "A4:77:33": "Google, Inc.",
    "A8:51:AB": "Google, Inc.",
    "B4:F1:DA": "Google, Inc.",
    "C8:2E:47": "Google, Inc.",
    "CC:C0:79": "Google, Inc.",
    "D4:F5:47": "Google, Inc.",
    "D8:6C:63": "Google, Inc.",
    "E4:F0:42": "Google, Inc.",
    "E8:B4:70": "Google, Inc.",
    "F0:72:EA": "Google, Inc.",
    "F4:03:04": "Google, Inc.",
    "F4:F5:D8": "Google, Inc.",
    "F4:F5:E8": "Google, Inc.",
    "F8:0F:F9": "Google, Inc.",
    "FA:8F:CA": "Google, Inc.",
}


def normalize_mac(mac: str) -> str:
    cleaned = mac.strip().replace("-", ":").replace(".", ":").upper()
    parts = [p.zfill(2) for p in cleaned.split(":") if p]
    if len(parts) == 6:
        return ":".join(parts)
    return cleaned


def lookup_google_nest_vendor(mac: str) -> str | None:
    """Return vendor label if MAC belongs to Google/Nest/Dropcam, else None."""
    norm = normalize_mac(mac)
    if len(norm) < 8:
        return None
    prefix = norm[:8]
    return GOOGLE_NEST_OUIS.get(prefix)
