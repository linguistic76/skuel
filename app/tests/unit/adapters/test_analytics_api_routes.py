"""Analytics API security/wiring pins (adapters/inbound/analytics_api.py).

Testing-gap roadmap item 6 (tranche 2, analytics/insight cluster): PIN tests
over the cross-domain analytics routes — auth gate (401), the days_back
clamp, response shaping from the metrics objects, and exact service args.
The factory takes ``register_analytics_routes(rt, analytics)`` — the route
decorator and the cross-domain analytics service it reads.
Harness mirrors ``test_choices_api_routes.py``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime
from unittest.mock import AsyncMock, MagicMock

import pytest
import time_machine
from fasthtml.common import fast_app
from starlette.testclient import TestClient

from adapters.inbound.analytics_api import register_analytics_routes
from core.utils.result_simplified import Result
from tests.helpers.forced_zone import forced_zone

_USER_UID = "user_owner"


def _fake_auth(request: object) -> str:
    return _USER_UID


def _velocity_metrics() -> MagicMock:
    metrics = MagicMock()
    metrics.user_uid = _USER_UID
    metrics.period_days = 30
    metrics.kus_mastered_per_week = 1.5
    metrics.paths_completed = 2
    metrics.total_learning_hours = 12.0
    metrics.velocity_trend = "steady"
    metrics.compared_to_previous_period = 10.0
    return metrics


@dataclass(frozen=True)
class _Harness:
    client: TestClient
    analytics: MagicMock


def _make_harness(
    monkeypatch: pytest.MonkeyPatch,
    *,
    authenticated: bool = True,
) -> _Harness:
    app, rt = fast_app(pico=False, default_hdrs=False)

    analytics = MagicMock()
    analytics.get_learning_velocity = AsyncMock(return_value=Result.ok(_velocity_metrics()))
    analytics.get_productivity_metrics = AsyncMock(
        return_value=Result.ok(
            {
                "user_uid": _USER_UID,
                "tasks_completed": 7,
                "first_completion_at": None,
                "last_completion_at": None,
                "velocity_window_days": 30,
                "tasks_completed_in_window": 5,
                "completion_velocity": 1.17,
            }
        )
    )
    analytics.get_habit_consistency = AsyncMock(
        return_value=Result.ok(
            {
                "user_uid": _USER_UID,
                "total_completions": 3,
                "first_completion_at": None,
                "last_completion_at": None,
                "consistency_window_days": 30,
                "completions_in_window": 2,
                "consistency_score": 0.47,
            }
        )
    )
    analytics.get_combined_dashboard = AsyncMock(return_value=Result.ok({"widgets": []}))

    if authenticated:
        monkeypatch.setattr("adapters.inbound.analytics_api.require_authenticated_user", _fake_auth)

    register_analytics_routes(rt, analytics)
    return _Harness(client=TestClient(app), analytics=analytics)


class TestAuthGate:
    def test_learning_velocity_unauthenticated_is_401(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        harness = _make_harness(monkeypatch, authenticated=False)

        response = harness.client.get("/api/analytics/learning-velocity")

        assert response.status_code == 401
        harness.analytics.get_learning_velocity.assert_not_awaited()


class TestLearningVelocity:
    def test_defaults_and_response_shape(self, monkeypatch: pytest.MonkeyPatch) -> None:
        harness = _make_harness(monkeypatch)

        response = harness.client.get("/api/analytics/learning-velocity")

        assert response.status_code == 200
        payload = response.json()
        assert payload["kus_mastered_per_week"] == 1.5
        assert payload["velocity_trend"] == "steady"
        harness.analytics.get_learning_velocity.assert_awaited_once_with(_USER_UID, 30)

    def test_days_back_clamped_to_365(self, monkeypatch: pytest.MonkeyPatch) -> None:
        harness = _make_harness(monkeypatch)

        response = harness.client.get("/api/analytics/learning-velocity?days_back=9999")

        assert response.status_code == 200
        harness.analytics.get_learning_velocity.assert_awaited_once_with(_USER_UID, 365)


class TestProductivity:
    def test_response_shape(self, monkeypatch: pytest.MonkeyPatch) -> None:
        harness = _make_harness(monkeypatch)

        response = harness.client.get("/api/analytics/productivity")

        assert response.status_code == 200
        payload = response.json()
        assert payload["tasks_completed"] == 7
        assert payload["first_completion_at"] is None
        harness.analytics.get_productivity_metrics.assert_awaited_once_with(_USER_UID)

    def test_the_velocity_window_is_served_with_the_rate(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A tasks/week figure is uninterpretable without the window it spans.

        ``completion_velocity`` is a rate over a fixed trailing window, not a
        lifetime average, and the derived ``tasks_completed`` beside it is a
        different quantity entirely — 7 currently completed, 5 of them recent,
        1.17 per week. Serving the rate alone invited exactly the confusion the
        old first→last denominator hid behind.
        """
        harness = _make_harness(monkeypatch)

        payload = harness.client.get("/api/analytics/productivity").json()

        assert payload["velocity_window_days"] == 30
        assert payload["tasks_completed_in_window"] == 5
        assert payload["completion_velocity"] == 1.17


class TestCompletionDaysAndMoments:
    def test_task_days_serialize_as_iso_dates(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """A task's completion is a calendar day, so the payload carries a bare date."""
        harness = _make_harness(monkeypatch)
        payload = harness.analytics.get_productivity_metrics.return_value.value
        payload["first_completion_at"] = date(2026, 7, 6)
        payload["last_completion_at"] = date(2026, 9, 18)

        response = harness.client.get("/api/analytics/productivity")

        assert response.status_code == 200
        body = response.json()
        assert (body["first_completion_at"], body["last_completion_at"]) == (
            "2026-07-06",
            "2026-09-18",
        )

    def test_habit_moments_serialize_as_iso_instants(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """A habit completion record carries an instant, so the payload carries one too."""
        harness = _make_harness(monkeypatch)
        payload = harness.analytics.get_habit_consistency.return_value.value
        payload["first_completion_at"] = datetime(2026, 9, 4, 7, 0, tzinfo=UTC)
        payload["last_completion_at"] = datetime(2026, 9, 4, 7, 0, tzinfo=UTC)

        response = harness.client.get("/api/analytics/habit-consistency")

        assert response.status_code == 200
        assert response.json()["first_completion_at"] == "2026-09-04T07:00:00+00:00"


class TestGeneratedAt:
    @pytest.mark.parametrize("metric", ["learning-velocity", "productivity", "habit-consistency"])
    def test_an_answer_names_the_moment_it_was_made_in_aware_utc(
        self, monkeypatch: pytest.MonkeyPatch, metric: str
    ) -> None:
        """Whatever zone the process runs in."""
        harness = _make_harness(monkeypatch)
        made = datetime(2027, 1, 2, 20, 30, tzinfo=UTC)

        with forced_zone("Asia/Bangkok"), time_machine.travel(made.timestamp(), tick=False):
            response = harness.client.get(f"/api/analytics/{metric}")

        assert response.status_code == 200
        assert response.json()["generated_at"] == "2027-01-02T20:30:00+00:00"


class TestDashboard:
    def test_dashboard_forwards_days_back(self, monkeypatch: pytest.MonkeyPatch) -> None:
        harness = _make_harness(monkeypatch)

        response = harness.client.get("/api/analytics/dashboard?days_back=14")

        assert response.status_code == 200
        harness.analytics.get_combined_dashboard.assert_awaited_once_with(_USER_UID, 14)
