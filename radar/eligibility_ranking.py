"""Step 6: deterministic rule-based eligibility labelling and transparent ranking (no LLM)."""

from __future__ import annotations

import json
import re
from datetime import date, datetime
from typing import Any

from radar.input_profile import BASE_DIR
from radar.models import EligibilityLabel, Event, Profile, RadarRequest
from radar.normalisation import IST

_VIT_ALIASES = (
    "vit",
    "vitians",
    "vit vellore",
    "vit chennai",
    "vit bhopal",
    "vit ap",
    "vellore institute of technology",
)


def load_interest_synonyms() -> dict[str, list[str]]:
    """Load tag -> keyword synonyms from config/interests.json."""
    path = BASE_DIR / "config" / "interests.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    return {str(k).strip().lower(): [str(w).strip().lower() for w in v] for k, v in raw.items()}


def _parse_team_bounds(text: str) -> tuple[int, int] | None:
    """Parse team size range like '2 to 4', '1 - 3', or '3' from text."""
    if not text or text.lower() == "not stated":
        return None
    range_m = re.search(r"(\d+)\s*(?:-|to|–)\s*(\d+)", text, flags=re.IGNORECASE)
    if range_m:
        lo, hi = int(range_m.group(1)), int(range_m.group(2))
        return (min(lo, hi), max(lo, hi))
    single_m = re.search(r"(?:team(?:\s+size)?\s*(?:of|:)?\s*)?(\d+)\s*members?", text, flags=re.IGNORECASE)
    if single_m:
        val = int(single_m.group(1))
        return (val, val)
    return None


def _extract_year_limits(text: str) -> set[int]:
    """Extract explicit study year requirements such as '2nd and 3rd year'."""
    low = text.lower()
    if "final year" in low:
        return {4}
    years: set[int] = set()
    for match in re.finditer(r"\b([1-5])(?:st|nd|rd|th)\b(?=[\s,\w/-]{0,20}\byear)", low):
        years.add(int(match.group(1)))
    if "fresher" in low or "first year" in low:
        years.add(1)
    if "second year" in low:
        years.add(2)
    if "third year" in low:
        years.add(3)
    if "fourth year" in low:
        years.add(4)
    return years


def _institution_matches_vit(text: str, profile_institution: str) -> bool:
    low = text.lower()
    aliases = list(_VIT_ALIASES)
    inst_low = profile_institution.strip().lower()
    if inst_low and inst_low not in aliases:
        aliases.append(inst_low)
    return any(re.search(rf"\b{re.escape(alias)}\b", low) for alias in aliases)


def evaluate_eligibility(event: Event, profile: Profile) -> tuple[EligibilityLabel, str]:
    """Evaluate eligibility deterministically from event.eligibility_text and event.team_size."""
    raw_elig = (event.eligibility_text or "").strip()
    low = raw_elig.lower()

    if not raw_elig or low == "not stated":
        # Even if eligibility_text is not stated, note team-size mismatch if solo vs >=2
        bounds = _parse_team_bounds(event.team_size)
        if bounds and not (bounds[0] <= profile.team_size <= bounds[1]):
            return (
                "likely eligible",
                f"No eligibility exclusions stated, though team size is {event.team_size} while profile team size is {profile.team_size}.",
            )
        return ("unclear", "No eligibility criteria stated on the event page.")

    # 1. Gender-restricted -> unclear (profile has no gender field)
    if re.search(r"\b(women\s*only|female\s*only|girls\s*only|for\s*women|women-only|non-binary\s*only)\b", low):
        return ("unclear", "Event is gender-restricted and the student profile does not include gender.")

    # 2. Invite-only -> not eligible
    if re.search(r"\b(by\s+invitation\s+only|invite[\s-]+only|invitation\s+only)\b", low):
        return ("not eligible", "Event is by invitation only.")

    # 3. Subject to approval / screening -> unclear
    if re.search(r"\b(subject\s+to\s+(?:host\s+)?approval|approval\s+required|subject\s+to\s+selection)\b", low):
        return ("unclear", "Registration is subject to host approval or selection.")

    # 4. Explicit open-to-all / all-colleges wording
    if re.search(
        r"\b(open\s+to\s+all|all\s+colleges(?:\s+and\s+universities)?|open\s+to\s+students\s+from\s+all\s+colleges|anyone\s+can\s+(?:join|participate)|no\s+restrictions)\b",
        low,
    ):
        bounds = _parse_team_bounds(event.team_size)
        if bounds and not (bounds[0] <= profile.team_size <= bounds[1]):
            return (
                "likely eligible",
                f"Open to all, though team size {event.team_size} differs from profile team size {profile.team_size}.",
            )
        return ("eligible", "Event is explicitly open to all / students from all colleges.")

    # 5. Named-institution restrictions (e.g., "Only for students of IIT Madras" vs "Open to VIT students only")
    restricted_inst_match = re.search(
        r"(?:only\s+for\s+(?:students\s+of\s+)?|exclusively\s+for\s+|restricted\s+to\s+|open\s+(?:only\s+)?to\s+)([a-z0-9\s,&().-]+?)(?:\s+students?)?(?:$|[\.;,])",
        raw_elig,
        flags=re.IGNORECASE,
    )
    if _institution_matches_vit(raw_elig, profile.institution) and (
        "only" in low or "vit" in low
    ):
        return ("eligible", f"Explicitly open to {profile.institution} students.")

    if restricted_inst_match and re.search(r"\b(only|exclusively|restricted)\b", low):
        target = restricted_inst_match.group(1).strip()
        # Distinguish institution restriction from generic "students only" or year limits
        if target and not re.search(r"^(?:students|all|undergraduates?|postgraduates?|engineering|college|\d+(?:st|nd|rd|th))", target, re.I):
            if not _institution_matches_vit(target, profile.institution):
                return ("not eligible", f"Restricted to students of {target}, not {profile.institution}.")

    # 6. Year-of-study restrictions
    year_limits = _extract_year_limits(raw_elig)
    if year_limits:
        if profile.year_of_study in year_limits:
            return ("eligible", f"Profile year {profile.year_of_study} matches allowed year(s) {sorted(year_limits)}.")
        years_str = ", ".join(str(y) for y in sorted(year_limits))
        return ("not eligible", f"Restricted to year(s) {years_str}; profile is year {profile.year_of_study}.")

    if "postgraduate only" in low and "undergraduate" not in low:
        return ("not eligible", "Restricted to postgraduate students.")

    # 7. Team size check (from team_size field or eligibility_text)
    bounds = _parse_team_bounds(raw_elig) or _parse_team_bounds(event.team_size)
    if bounds and not (bounds[0] <= profile.team_size <= bounds[1]):
        return (
            "likely eligible",
            f"Compatible if you adjust your team: team size is {bounds[0]} to {bounds[1]} members while profile team size is {profile.team_size}.",
        )

    # 8. Generic student / undergraduate / engineering tags (common on Unstop)
    if re.search(r"\b(undergraduate|engineering\s+students?|college\s+students?|students?\s+only)\b", low):
        return ("likely eligible", "Listed for undergraduate / engineering students with no college exclusion stated.")

    return ("unclear", "Eligibility wording does not clearly confirm or exclude this student profile.")


def _parse_iso_date(val: str) -> date | None:
    if not val or val == "not stated":
        return None
    m = re.match(r"^(\d{4}-\d{2}-\d{2})", val)
    if not m:
        return None
    try:
        return date.fromisoformat(m.group(1))
    except ValueError:
        return None


def _score_interests(event: Event, interests: list[str], synonyms: dict[str, list[str]]) -> tuple[int, str]:
    if not interests:
        return 0, "interests 0/50 (no interests requested)"

    searchable = " ".join(
        [
            event.event_name,
            " ".join(t for t in event.themes if t != "not stated"),
            event.organiser if event.organiser != "not stated" else "",
            event.eligibility_text if event.eligibility_text != "not stated" else "",
        ]
    ).lower()

    matched_tags: list[str] = []
    evidence: list[str] = []
    for raw_tag in interests:
        tag = raw_tag.strip().lower()
        if not tag:
            continue
        keywords = list(synonyms.get(tag, [tag]))
        if tag not in keywords:
            keywords.insert(0, tag)
        hit = next(
            (kw for kw in keywords if re.search(rf"(?<![a-z0-9]){re.escape(kw)}(?![a-z0-9])", searchable)),
            None,
        )
        if hit:
            matched_tags.append(raw_tag.strip())
            evidence.append(f"{raw_tag.strip()}->{hit}")

    total_tags = len([t for t in interests if t.strip()])
    score = round(50 * len(matched_tags) / total_tags) if total_tags else 0
    if evidence:
        return score, f"interests {score}/50 (matched {', '.join(evidence)})"
    return 0, f"interests 0/50 (no match for {', '.join(interests)})"


def _score_urgency(event: Event, today: date) -> tuple[int, str, int]:
    target_val = event.registration_deadline if event.registration_deadline != "not stated" else event.start_date
    target_label = "deadline" if event.registration_deadline != "not stated" else "start"
    target_date = _parse_iso_date(target_val)

    if target_date is None:
        return 0, "urgency 0/30 (date not stated)", 9999

    days = (target_date - today).days
    if days < 0:
        return 0, f"urgency 0/30 ({target_label} {target_val} passed)", 9999
    if days <= 7:
        return 30, f"urgency 30/30 ({target_label} {target_val}, {days}d away)", days
    if days <= 14:
        return 20, f"urgency 20/30 ({target_label} {target_val}, {days}d away)", days
    if days <= 30:
        return 10, f"urgency 10/30 ({target_label} {target_val}, {days}d away)", days
    return 5, f"urgency 5/30 ({target_label} {target_val}, {days}d away)", days


def _parse_rupee_amount(prize_text: str) -> float | None:
    """Parse Indian Rupee prize amount; return None if not stated or not in rupees."""
    if not prize_text or prize_text.strip().lower() == "not stated":
        return None
    low = prize_text.lower()
    is_rupees = any(tok in low for tok in ("₹", "inr", "rs", "rupee", "lakh", "lac", "crore"))
    if not is_rupees:
        return None

    m = re.search(r"([\d,]+(?:\.\d+)?)\s*(crore|cr|lakh|lac|k)?", low)
    if not m:
        return None
    num_str = m.group(1).replace(",", "")
    try:
        amount = float(num_str)
    except ValueError:
        return None

    unit = (m.group(2) or "").lower()
    if unit in {"crore", "cr"}:
        amount *= 10_000_000
    elif unit in {"lakh", "lac"}:
        amount *= 100_000
    elif unit == "k":
        amount *= 1_000
    return amount


def _score_prize(event: Event) -> tuple[int, str]:
    raw = (event.prize_pool or "").strip()
    if not raw or raw.lower() == "not stated":
        return 0, "prize 0/20 (not stated)"

    amount = _parse_rupee_amount(raw)
    if amount is None:
        return 0, f"prize 0/20 (not in rupees: {raw})"
    if amount >= 100_000:
        return 20, f"prize 20/20 ({raw})"
    return 10, f"prize 10/20 ({raw})"


def evaluate_and_rank(
    events: list[Event],
    request: RadarRequest,
    *,
    today: date | None = None,
) -> tuple[list[Event], dict[str, int]]:
    """Apply rule-based eligibility and transparent ranking (not-eligible events sorted last)."""
    ref_today = today or datetime.now(IST).date()
    synonyms = load_interest_synonyms()

    scored: list[tuple[tuple[int, int, int, str], Event]] = []
    label_counts: dict[str, int] = {
        "eligible": 0,
        "likely eligible": 0,
        "not eligible": 0,
        "unclear": 0,
    }

    for ev in events:
        label, elig_reason = evaluate_eligibility(ev, request.profile)
        label_counts[label] += 1

        int_score, int_reason = _score_interests(ev, request.interests, synonyms)
        urg_score, urg_reason, days_sort = _score_urgency(ev, ref_today)
        prz_score, prz_reason = _score_prize(ev)

        total_score = int_score + urg_score + prz_score
        rank_reason = f"Total {total_score}/100: {int_reason}; {urg_reason}; {prz_reason}."
        if label == "not eligible":
            rank_reason += " Sorted after eligible/unclear events."

        updated = ev.model_copy(
            update={
                "eligibility_label": label,
                "eligibility_reason": elig_reason,
                "match_score": total_score,
                "rank_reason": rank_reason,
            }
        )
        not_elig_flag = 1 if label == "not eligible" else 0
        sort_key = (not_elig_flag, -total_score, days_sort, updated.event_name.lower())
        scored.append((sort_key, updated))

    scored.sort(key=lambda pair: pair[0])
    return [ev for _, ev in scored], label_counts
