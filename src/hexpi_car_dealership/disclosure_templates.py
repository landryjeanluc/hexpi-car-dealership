"""Region-configurable used-vehicle disclosure checklists.

Ontario (OMVIC/MVDA) is the only in-scope jurisdiction with a richly codified
mandatory-disclosure regime, so it is fully populated and its items are marked
required. Atlantic provinces are genuinely thin at the regulator level (research
2026-06-18): NB confirms a water-damage disclosure obligation (CPWALA); NS has
no enacted itemized disclosure act (Bill 172 never passed — licensing/license-
risk only); PEI/NL have no confirmed itemized regime. So for Atlantic provinces
this is a BEST-PRACTICE deal-documentation checklist (most items required=False,
"verify locally"), not a statutory compliance mandate.

This ASSISTS; it does not replace legal/compliance sign-off, and rules change —
treat the Atlantic sets as a starting checklist to confirm with counsel.

Item: {code, label, category, required}.
Categories: odometer | identity | prior_use | branding | damage | history | financial | inspection
"""
from __future__ import annotations

# ── Ontario — OMVIC / MVDA (O. Reg. 333/08) — codified mandatory disclosures ──
_ON_ITEMS = [
    {"code": "distance", "label": "Odometer/distance accurate within 5% or 1,000 km", "category": "odometer", "required": True},
    {"code": "make_model_year", "label": "Make, model and year accurate", "category": "identity", "required": True},
    {"code": "materially_different", "label": "Not materially different from original/advertised spec", "category": "identity", "required": True},
    {"code": "prior_daily_rental", "label": "Prior use as a daily rental", "category": "prior_use", "required": True},
    {"code": "prior_lease", "label": "Prior use as a lease/lease-buyback (if applicable)", "category": "prior_use", "required": True},
    {"code": "prior_police_emergency", "label": "Prior use as police / emergency vehicle", "category": "prior_use", "required": True},
    {"code": "prior_taxi_limo", "label": "Prior use as taxi / limousine", "category": "prior_use", "required": True},
    {"code": "theft_recovery", "label": "Theft-and-recovery history", "category": "history", "required": True},
    {"code": "out_of_province", "label": "Registered out of province/country", "category": "history", "required": True},
    {"code": "branding", "label": "Title brand: salvage / rebuilt / irreparable", "category": "branding", "required": True},
    {"code": "total_loss", "label": "Declared a total loss by an insurer", "category": "branding", "required": True},
    {"code": "fire_damage", "label": "Fire damage", "category": "damage", "required": True},
    {"code": "flood_damage", "label": "Flood damage (water reaching floorboards)", "category": "damage", "required": True},
    {"code": "structural_damage", "label": "Structural / frame damage (any amount)", "category": "damage", "required": True},
    {"code": "repairs_over_3000", "label": "Accident repairs over $3,000 (+ total if known)", "category": "damage", "required": True},
    {"code": "two_panels", "label": "Two or more adjacent non-bumper panels replaced", "category": "damage", "required": True},
    {"code": "liens", "label": "Liens / encumbrances", "category": "financial", "required": True},
]

# ── Best-practice deal-documentation set (jurisdiction-agnostic) ──────────────
def _best_practice(*, water_required: bool = False) -> list[dict]:
    return [
        {"code": "odometer", "label": "Odometer reading recorded & accurate", "category": "odometer", "required": True},
        {"code": "accident_history", "label": "Known accident/damage history disclosed", "category": "damage", "required": False},
        {"code": "branding", "label": "Title brand (salvage/rebuilt) disclosed if any", "category": "branding", "required": False},
        {"code": "water_damage", "label": "Water/flood damage disclosed", "category": "damage", "required": water_required},
        {"code": "prior_use", "label": "Prior use (rental/lease/taxi/police) disclosed if known", "category": "prior_use", "required": False},
        {"code": "out_of_province", "label": "Out-of-province history disclosed", "category": "history", "required": False},
        {"code": "liens", "label": "Liens / encumbrances cleared or disclosed", "category": "financial", "required": True},
        {"code": "safety", "label": "Safety inspection / certification status", "category": "inspection", "required": False},
        {"code": "history_report", "label": "Vehicle history report (CARFAX) obtained/reviewed", "category": "history", "required": False},
    ]


JURISDICTIONS: dict[str, dict] = {
    "ON": {
        "name": "Ontario",
        "regulator": "OMVIC — Motor Vehicle Dealers Act (O. Reg. 333/08)",
        "note": "Codified mandatory disclosures; missing/inaccurate items can trigger "
                "a 90-day rescission right. Made in writing on the purchase agreement.",
        "statutory": True,
        "items": _ON_ITEMS,
    },
    "NB": {
        "name": "New Brunswick",
        "regulator": "FCNB — Consumer Product Warranty and Liability Act",
        "note": "Water-damage disclosure is the confirmed dealer obligation; the rest "
                "is best-practice documentation. Verify other obligations locally.",
        "statutory": False,
        "items": _best_practice(water_required=True),
    },
    "NS": {
        "name": "Nova Scotia",
        "regulator": "Service NS / Motor Vehicle Act (NS Reg 11/95 — licensing)",
        "note": "No enacted itemized disclosure act (Bill 172 never passed). License "
                "risk applies. Best-practice checklist — verify obligations locally.",
        "statutory": False,
        "items": _best_practice(),
    },
    "PE": {
        "name": "Prince Edward Island",
        "regulator": "Highway Safety Division — Highway Traffic Act (licensing)",
        "note": "No confirmed itemized disclosure regime. Best-practice checklist — "
                "verify obligations locally.",
        "statutory": False,
        "items": _best_practice(),
    },
    "NL": {
        "name": "Newfoundland & Labrador",
        "regulator": "Service NL / Consumer Protection (not established in research)",
        "note": "Disclosure regime not established. Best-practice checklist — verify "
                "obligations locally.",
        "statutory": False,
        "items": _best_practice(),
    },
    "GENERAL": {
        "name": "General (best practice)",
        "regulator": "Best practice — no specific jurisdiction",
        "note": "Jurisdiction-agnostic good-practice deal documentation + audit trail.",
        "statutory": False,
        "items": _best_practice(),
    },
}


def jurisdictions() -> list[dict]:
    return [
        {"code": k, "name": v["name"], "regulator": v["regulator"],
         "statutory": v["statutory"], "note": v["note"]}
        for k, v in JURISDICTIONS.items()
    ]


def items_for(jurisdiction: str) -> list[dict]:
    j = JURISDICTIONS.get(jurisdiction) or JURISDICTIONS["GENERAL"]
    # Return copies so callers can mutate per-deal state freely.
    return [dict(it) for it in j["items"]]


def meta_for(jurisdiction: str) -> dict:
    j = JURISDICTIONS.get(jurisdiction) or JURISDICTIONS["GENERAL"]
    return {"regulator": j["regulator"], "note": j["note"], "statutory": j["statutory"]}
