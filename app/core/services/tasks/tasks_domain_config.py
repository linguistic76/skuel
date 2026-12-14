"""The Tasks domain's one ``DomainConfig``, shared by the facade and every sub-service.

Every ``BaseService`` of the domain sets ``_config = TASKS_DOMAIN_CONFIG``, so a range,
search or category read answers the same way whichever service serves it. This module
imports no service: the facade imports the sub-services, and both import this.

A cancelled task is finished: a range read that leaves out finished items
(``include_completed=False``) leaves out COMPLETED and CANCELLED. The Today lens derives
its status rule from this set (``ui/today/membership.py``).
"""

from core.models.enums import EntityStatus
from core.models.task.task import Task
from core.models.task.task_dto import TaskDTO
from core.services.domain_config import DomainConfig, create_activity_domain_config

TASKS_DOMAIN_CONFIG: DomainConfig = create_activity_domain_config(
    dto_class=TaskDTO,
    model_class=Task,
    date_field="due_date",
    completed_statuses=(EntityStatus.COMPLETED.value, EntityStatus.CANCELLED.value),
)
