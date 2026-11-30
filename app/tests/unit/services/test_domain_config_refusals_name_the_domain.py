"""A refused ``DomainConfig`` names the domain it configures.

``__post_init__`` refuses five inconsistent configurations. Each refusal names the domain
as ``BaseService.config_lookup_label`` does for a configured service: by its
``config_lookup_label``, else by its model class.
"""

from __future__ import annotations

from typing import Any

import pytest

from core.models.enums import SearchVisibility
from core.models.relationship_names import RelationshipName
from core.models.task.task import Task
from core.models.task.task_dto import TaskDTO
from core.services.domain_config import DomainConfig

#: Each refusal, keyed by the field it names, with the value that triggers it.
# boundary: each refused field takes a value of its own type (or a wrong one, by design)
REFUSALS: dict[str, dict[str, Any]] = {
    "search_fields": {"search_fields": ()},
    "ownership_property": {"ownership_property": "owner-uid OR 1=1"},
    "search_visibility": {"search_visibility": SearchVisibility.OWNER_OR_AUDIENCE},
    "prerequisite_relationships": {
        "prerequisite_relationships": [RelationshipName.REQUIRES_KNOWLEDGE]
    },
    "graph_enrichment_patterns": {
        "graph_enrichment_patterns": [("APPLIES_KNOWLEDGE", "Entity", "applied_knowledge")]
    },
}


def _refusal(**fields: Any) -> str:  # boundary: forwards the DomainConfig keywords
    with pytest.raises((ValueError, TypeError)) as raised:
        DomainConfig(dto_class=TaskDTO, model_class=Task, **fields)
    return str(raised.value)


@pytest.mark.parametrize("field", sorted(REFUSALS))
def test_a_refusal_names_the_lookup_label(field: str) -> None:
    message = _refusal(config_lookup_label="Chore", **REFUSALS[field])

    assert message.startswith("DomainConfig for Chore: ")
    assert field in message


@pytest.mark.parametrize("field", sorted(REFUSALS))
def test_without_a_lookup_label_a_refusal_names_the_model_class(field: str) -> None:
    message = _refusal(**REFUSALS[field])

    assert message.startswith("DomainConfig for Task: ")
    assert field in message
