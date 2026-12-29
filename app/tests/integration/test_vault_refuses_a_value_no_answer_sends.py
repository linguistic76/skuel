"""A vault file holding, in a field stored as JSON text, a value no JSON answer sends is refused.

The mapper stores a dict as JSON text, and reads a value authored as JSON text the same
way; Python's JSON writes and reads back ``NaN`` and the infinities, a lone surrogate, and nesting past the serializer's depth. A JSON answer
sends none of them: read, the model holds the value, and the search hub's answer, which
sends each top result's entity whole, fails. The content-vault sync refuses each such
file, naming the field and why, and stores the files beside it. A value nested as deep as
that answer can hold is stored and sent; one level deeper, written past the door, fails
the answer. The syncs run through ``VaultReconciler`` over temp vaults and the
bootstrapped app's graph.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from adapters.inbound.fasthtml_types import FastHTMLApp
from core.services.vault.vault_descriptor import VaultKind
from tests.helpers.seed_uids import seed_user_uid
from tests.integration._activity_link_rig import signed_in_client
from tests.integration._app_boot import NEEDS_THE_APP
from tests.integration.test_vault_refuses_a_wrong_kind_scalar import _reconciler, _reported, _stored

if TYPE_CHECKING:
    from core.ports.vault_bridge_protocol import VaultSyncStats

pytestmark = [pytest.mark.asyncio(loop_scope="session"), NEEDS_THE_APP]

MARK = "zzzunsendvault"
ADMIN = seed_user_uid(f"{MARK}_admin")
READER = seed_user_uid(f"{MARK}_reader")
WORD = "zzzunsendvault"

#: The deepest a field's value nests and is still sent by the search hub's answer.
DEEPEST_SENT = 249

REFUSED = {
    "ps.unsendable-vault.nan": ("path_step", "{a: .nan}", "not JSON compliant: nan"),
    "ps.unsendable-vault.inf": ("path_step", "{a: [1, -.inf]}", "not JSON compliant: -inf"),
    "ku.unsendable-vault.surrogate": ("ku", """'{"a": "\\udc80"}'""", "surrogates not allowed"),
    "ps.unsendable-vault.deep": ("path_step", "DEEP+1", "Maximum serialization depth exceeded"),
    "ps.unsendable-vault.quoted": ("path_step", "'{\"weight\": 1e400}'", "not JSON compliant: inf"),
}
STORED = {
    "ps.unsendable-vault.plain": ("path_step", "{a: 1.5, b: text}"),
    "ps.unsendable-vault.deepest": ("path_step", "DEEP"),
}
PAST_THE_DOOR = "ps.unsendable-vault.past"


def _nested(depth: int) -> dict[str, Any]:  # boundary: a JSON object
    value: dict[str, Any] = {"leaf": 1}  # boundary: a JSON object
    for _ in range(depth - 1):
        value = {"a": value}
    return value


def _metadata(authored: str) -> str:
    if authored == "DEEP":
        return json.dumps(_nested(DEEPEST_SENT))
    if authored == "DEEP+1":
        return json.dumps(_nested(DEEPEST_SENT + 1))
    return authored


def _file(uid: str, kind: str, metadata: str) -> str:
    return (
        f"---\nuid: {uid}\ntype: {kind}\ntitle: {WORD} {uid.rsplit('.', 1)[-1]}\n"
        f"publication_state: published\nmetadata: {_metadata(metadata)}\n---\n\nbody\n"
    )


async def _sync(services: Any, tmp_path: Path) -> VaultSyncStats:  # boundary: Services
    content_root, personal_root, family = (tmp_path / "content", tmp_path / "me", tmp_path / "all")
    for directory in (content_root, personal_root, family):
        directory.mkdir(parents=True)
    for uid, (kind, metadata, _) in REFUSED.items():
        (content_root / f"{uid}.md").write_text(_file(uid, kind, metadata))
    for uid, (kind, metadata) in STORED.items():
        (content_root / f"{uid}.md").write_text(_file(uid, kind, metadata))
    synced = await _reconciler(services, content_root, personal_root, family).sync(
        VaultKind.CONTENT, ADMIN
    )
    assert synced.is_ok, synced.is_error and synced.expect_error().message
    return synced.value


async def _remove(services: Any) -> None:  # boundary: Services
    async with services.neo4j_driver.session() as session:
        await session.run(
            "MATCH (n:Entity) WHERE n.uid IN $uids DETACH DELETE n",
            uids=[*REFUSED, *STORED, PAST_THE_DOOR],
        )


async def test_each_file_holding_a_value_no_answer_sends_is_refused_and_the_rest_stored(
    skuel_app: FastHTMLApp, tmp_path: Path
) -> None:
    services = skuel_app.state.services
    try:
        stats = await _sync(services, tmp_path)
        stored = {uid: await _stored(services, "Entity", uid, "uid") for uid in (*REFUSED, *STORED)}
    finally:
        await _remove(services)

    for uid, (_, _, why) in REFUSED.items():
        [report] = _reported(stats, f"{uid}.md")
        assert "'metadata' holds " in report
        assert "which no answer can send (" in report
        assert why in report
        assert report.endswith("— fix or remove the line")
        assert stored[uid] == (False, None)
    for uid in STORED:
        assert _reported(stats, f"{uid}.md") == []
        assert stored[uid] == (True, uid)


async def test_the_deepest_stored_value_is_sent_and_one_level_deeper_fails_the_answer(
    skuel_app: FastHTMLApp, tmp_path: Path
) -> None:
    services = skuel_app.state.services
    try:
        await _sync(services, tmp_path)
        async with signed_in_client(skuel_app, READER, MARK) as http:
            sent = await http.post(
                "/api/search/unified", data={"query": WORD, "entity_types": "path_step"}
            )
            async with services.neo4j_driver.session() as session:
                await session.run(
                    "MATCH (n:PathStep {uid: 'ps.unsendable-vault.deepest'}) "
                    "SET n.metadata = $deeper",
                    deeper=json.dumps(_nested(DEEPEST_SENT + 1)),
                )
            deeper = await http.post(
                "/api/search/unified", data={"query": WORD, "entity_types": "path_step"}
            )
    finally:
        await _remove(services)

    assert sent.status_code == 200, sent.text
    assert {result["uid"] for result in sent.json()["top_results"]} == set(STORED)
    assert deeper.status_code == 500
