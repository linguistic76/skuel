"""The Goals domain's one ``DomainConfig``, shared by the facade and every sub-service.

Every ``BaseService`` of the domain sets ``_config = GOALS_DOMAIN_CONFIG``, so a range,
search or category read answers the same way whichever service serves it. This module
imports no service: the facade imports the sub-services, and both import this.

A cancelled goal is finished: a range read that leaves out finished items
(``include_completed=False``) leaves out COMPLETED and CANCELLED. A goal's category is
its ``domain`` field.
"""

from core.models.enums import EntityStatus
from core.models.goal.goal import Goal
from core.models.goal.goal_dto import GoalDTO
from core.services.domain_config import DomainConfig, create_activity_domain_config

GOALS_DOMAIN_CONFIG: DomainConfig = create_activity_domain_config(
    dto_class=GoalDTO,
    model_class=Goal,
    date_field="target_date",
    completed_statuses=(EntityStatus.COMPLETED.value, EntityStatus.CANCELLED.value),
    category_field="domain",
)
