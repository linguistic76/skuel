"""The Events domain's one ``DomainConfig``, shared by the facade and every sub-service.

Every ``BaseService`` of the domain sets ``_config = EVENTS_DOMAIN_CONFIG``, so a range,
search or category read answers the same way whichever service serves it. This module
imports no service: the facade imports the sub-services, and both import this.

Events are ordered by ``event_date``, not ``created_at``, and ``get_upcoming`` /
``get_overdue`` break a same-day tie by ``start_time``.
"""

from core.models.enums import EntityStatus
from core.models.event.event import Event
from core.models.event.event_dto import EventDTO
from core.services.domain_config import DomainConfig, create_activity_domain_config

EVENTS_DOMAIN_CONFIG: DomainConfig = create_activity_domain_config(
    dto_class=EventDTO,
    model_class=Event,
    date_field="event_date",
    completed_statuses=(EntityStatus.COMPLETED.value,),
    search_order_by="event_date",
    temporal_secondary_sort="start_time",
)
