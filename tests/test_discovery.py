"""Unit tests for radar.discovery."""

from __future__ import annotations

from radar.discovery import is_luma_listing_url


def test_is_luma_listing_url_accepts_discover_and_rejects_short_event_slugs() -> None:
    assert is_luma_listing_url("https://luma.com/discover/bengaluru") is True
    assert is_luma_listing_url("https://lu.ma/discover/new-delhi") is True
    assert is_luma_listing_url("https://luma.com/k1jxc52q") is False
    assert is_luma_listing_url("https://luma.com/signin") is False
    assert is_luma_listing_url("https://example.com/discover") is False
