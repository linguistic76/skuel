"""The Principles domain's one ``DomainConfig``, shared by the facade and every sub-service.

Every ``BaseService`` of the domain sets ``_config = PRINCIPLES_DOMAIN_CONFIG``, so a
range, search or category read answers the same way whichever service serves it. This
module imports no service: the facade imports the sub-services, and both import this.

A principle is finished when ARCHIVED. Its category is its ``principle_category`` field.

Keyword search reaches ``title``, ``statement`` (a principle's core text) and
``description``. ``why_important`` is a real column but deliberately not in the keyword
surface: ``Goal.why_important`` (the same field on the only other domain that has one) is
not searched either, and the two keyword surfaces — these ``search_fields`` and
``principle_fulltext_idx`` — are kept identical on purpose. Adding it to both needs a
DROP+CREATE (see ``neo4j_schema_manager.FULLTEXT_INDEX_DEFINITIONS``). Its text is still
retrievable semantically: ``EMBEDDING_FIELD_MAPS[PRINCIPLE]`` carries it.
"""

from core.models.enums import EntityStatus
from core.models.principle.principle import Principle
from core.models.principle.principle_dto import PrincipleDTO
from core.services.domain_config import DomainConfig, create_activity_domain_config

PRINCIPLES_DOMAIN_CONFIG: DomainConfig = create_activity_domain_config(
    dto_class=PrincipleDTO,
    model_class=Principle,
    date_field="created_at",
    completed_statuses=(EntityStatus.ARCHIVED.value,),
    search_fields=("title", "statement", "description"),
    category_field="principle_category",
)
