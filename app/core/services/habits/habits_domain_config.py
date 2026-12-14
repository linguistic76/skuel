"""The Habits domain's one ``DomainConfig``, shared by the facade and every sub-service.

Every ``BaseService`` of the domain sets ``_config = HABITS_DOMAIN_CONFIG``, so a range,
search or category read answers the same way whichever service serves it. This module
imports no service: the facade imports the sub-services, and both import this.

A habit has no due date, so its range reads match ``created_at`` (and ``get_upcoming`` /
``get_overdue`` answer nothing). A habit is finished when ARCHIVED. Its category is its
``habit_category`` field.
"""

from core.models.enums import EntityStatus
from core.models.habit.habit import Habit
from core.models.habit.habit_dto import HabitDTO
from core.services.domain_config import DomainConfig, create_activity_domain_config

HABITS_DOMAIN_CONFIG: DomainConfig = create_activity_domain_config(
    dto_class=HabitDTO,
    model_class=Habit,
    date_field="created_at",
    completed_statuses=(EntityStatus.ARCHIVED.value,),
    category_field="habit_category",
)
