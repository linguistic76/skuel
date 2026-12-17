"""A create request builds an ``Askesis``; an update request builds the patch it writes.

- ``Askesis.from_request`` holds each mode as its member, whether the request was
  given the mode (Pydantic's ``use_enum_values`` hands back the value) or left it at
  its default (the member), and takes a uid from ``UIDGenerator``.
- ``AskesisCoreService.update_askesis`` writes only the Askesis fields the request
  sets, with the two stamps, so it never writes back a field another writer changed.
"""

from __future__ import annotations

from typing import Any

import pytest

from core.models.askesis.askesis import Askesis
from core.models.askesis.askesis_request import AskesisCreateRequest, AskesisUpdateRequest
from core.models.enums import GuidanceMode
from core.models.enums.askesis_enums import QueryComplexity
from core.services.askesis.askesis_core_service import AskesisCoreService
from core.utils.result_simplified import Result
from tests.helpers.seed_uids import seed_user_uid


class TestCreateRequest:
    def test_explicit_values(self) -> None:
        request = AskesisCreateRequest(
            name="My Askesis",
            version="2.0",
            preferred_guidance_mode=GuidanceMode.SOCRATIC,
            preferred_complexity_level=QueryComplexity.COMPLEX,
        )

        askesis = Askesis.from_request(request, user_uid=seed_user_uid("alice"))

        assert askesis.user_uid == seed_user_uid("alice")
        assert askesis.name == "My Askesis"
        assert askesis.version == "2.0"
        assert askesis.preferred_guidance_mode is GuidanceMode.SOCRATIC
        assert askesis.preferred_complexity_level is QueryComplexity.COMPLEX

    def test_defaults_are_members(self) -> None:
        askesis = Askesis.from_request(AskesisCreateRequest(), user_uid=seed_user_uid("bob"))

        assert askesis.preferred_guidance_mode is GuidanceMode.DIRECT
        assert askesis.preferred_complexity_level is QueryComplexity.MODERATE

    def test_uid_comes_from_the_uid_generator(self) -> None:
        askesis = Askesis.from_request(AskesisCreateRequest(), user_uid=seed_user_uid("charlie"))

        assert askesis.uid.startswith("askesis_")
        assert seed_user_uid("charlie") not in askesis.uid


class _RecordingBackend:
    """Answers ``update`` as the backend does, and keeps the patch it was handed."""

    def __init__(self) -> None:
        self.patches: list[dict[str, Any]] = []  # boundary: the patch a service writes

    async def update(self, uid: str, changes: dict[str, Any]) -> Result[Askesis]:  # boundary: patch
        self.patches.append(changes)
        return Result.ok(Askesis(uid=uid, user_uid=seed_user_uid("dana")))


async def _patch_for(request: AskesisUpdateRequest) -> dict[str, Any]:  # boundary: patch
    backend = _RecordingBackend()
    result = await AskesisCoreService(backend=backend).update_askesis("askesis_existing", request)  # type: ignore[arg-type]
    assert result.is_ok
    (patch,) = backend.patches
    return patch


_STAMPS = {"last_intelligence_update", "last_interaction"}


@pytest.mark.asyncio
class TestUpdateRequest:
    async def test_patches_only_the_fields_the_request_sets(self) -> None:
        patch = await _patch_for(AskesisUpdateRequest(name="Renamed"))

        assert set(patch) == {"name"} | _STAMPS
        assert patch["name"] == "Renamed"

    async def test_a_mode_is_written_as_its_value(self) -> None:
        patch = await _patch_for(
            AskesisUpdateRequest(preferred_guidance_mode=GuidanceMode.SOCRATIC)
        )

        assert patch["preferred_guidance_mode"] == "socratic"
        assert "name" not in patch

    async def test_a_setting_askesis_does_not_hold_is_not_written(self) -> None:
        patch = await _patch_for(
            AskesisUpdateRequest(learning_mode="adaptive", proactive_guidance_enabled=True)
        )

        assert set(patch) == _STAMPS

    async def test_an_empty_request_writes_only_the_stamps(self) -> None:
        assert set(await _patch_for(AskesisUpdateRequest())) == _STAMPS
