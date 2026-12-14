"""The Choices domain's one ``DomainConfig``, shared by the facade and every sub-service.

Every ``BaseService`` of the domain sets ``_config = CHOICES_DOMAIN_CONFIG``, so a range,
search or category read answers the same way whichever service serves it. This module
imports no service: the facade imports the sub-services, and both import this.

A choice's date is its ``decision_deadline``.
"""

from core.models.choice.choice import Choice
from core.models.choice.choice_dto import ChoiceDTO
from core.models.enums import EntityStatus
from core.services.domain_config import DomainConfig, create_activity_domain_config

CHOICES_DOMAIN_CONFIG: DomainConfig = create_activity_domain_config(
    dto_class=ChoiceDTO,
    model_class=Choice,
    date_field="decision_deadline",
    completed_statuses=(EntityStatus.COMPLETED.value,),
)
