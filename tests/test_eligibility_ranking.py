"""Unit tests for radar.eligibility_ranking (Step 6 exact cases + ranking determinism)."""

from __future__ import annotations

from datetime import date

from radar.eligibility_ranking import evaluate_and_rank, evaluate_eligibility
from radar.input_profile import build_request
from radar.models import Event, Profile


def test_eligibility_exact_cases() -> None:
    vit_y1_solo = Profile(institution="VIT", year_of_study=1, team_size=1)

    cases = [
        ("Open to all", "eligible", None),
        ("Open to students from all colleges and universities", "eligible", None),
        ("Only for students of IIT Madras", "not eligible", None),
        ("Open to VIT students only", "eligible", None),
        ("Open for 2nd and 3rd year students", "not eligible", None),
        ("Team size: 2 to 4 members", "likely eligible", "team size"),
        ("", "unclear", None),
        ("Women only", "unclear", None),
        ("By invitation only", "not eligible", None),
        ("Students may apply subject to approval", "unclear", None),
    ]

    for text, expected_label, required_phrase in cases:
        ev = Event(event_name="Test Event", eligibility_text=text)
        label, reason = evaluate_eligibility(ev, vit_y1_solo)
        assert label == expected_label, f"Failed for '{text}': got {label} ({reason})"
        assert reason.strip()
        if required_phrase:
            assert required_phrase in reason.lower()


def test_ranking_differs_by_interests_and_not_eligible_sorts_last() -> None:
    today = date(2026, 12, 14)
    events = [
        Event(
            event_name="AI Agents Hack",
            themes=["AI", "GenAI"],
            start_date="2026-12-20",
            prize_pool="₹ 1,50,000",
            eligibility_text="Open to all",
        ),
        Event(
            event_name="UI Design Sprint",
            themes=["Design", "Web"],
            start_date="2026-12-20",
            prize_pool="₹ 50,000",
            eligibility_text="Open to all",
        ),
        Event(
            event_name="IIT Only AI Summit",
            themes=["AI"],
            start_date="2026-12-16",
            prize_pool="₹ 2,00,000",
            eligibility_text="Only for students of IIT Madras",
        ),
    ]

    req_ai = build_request(interests="AI/ML", year_of_study=1, team_size=3)
    ranked_ai, _ = evaluate_and_rank(events, req_ai, today=today)
    assert ranked_ai[0].event_name == "AI Agents Hack"
    assert ranked_ai[-1].event_name == "IIT Only AI Summit"
    assert ranked_ai[-1].eligibility_label == "not eligible"
    assert "ai" in ranked_ai[0].rank_reason.lower()

    req_design = build_request(interests="web,design", year_of_study=3, team_size=1)
    ranked_design, _ = evaluate_and_rank(events, req_design, today=today)
    assert ranked_design[0].event_name == "UI Design Sprint"
    assert ranked_design[0].match_score > ranked_design[1].match_score
    assert "design" in ranked_design[0].rank_reason.lower()

    # Deterministic repeat run
    ranked_ai_2, _ = evaluate_and_rank(events, req_ai, today=today)
    assert [e.event_name for e in ranked_ai] == [e.event_name for e in ranked_ai_2]
