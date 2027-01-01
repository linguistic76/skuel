"""
Base Request Models
===================

Provides base classes for request models to ensure consistent configuration
and eliminate duplicate model_config declarations.

Usage:
    from core.models.request_base import CreateRequestBase

    class TaskCreateRequest(CreateRequestBase):
        title: str = Field(min_length=1, max_length=200)
        # ... no need for model_config

Benefits:
- Eliminates ~4 lines of model_config boilerplate per request model
- Ensures consistent Pydantic V2 serialization behavior
- Centralizes configuration changes

A category a client chooses is typed ``Category``: a ``Domain`` that is a
subject area. A system domain (``knowledge``, ``tasks``, ...) names a kind of
entity, not what one is about, and is refused.

A ``datetime`` a client supplies is typed ``ClientDateTime``: an offset-less
value (a ``datetime-local`` field, a JSON string without an offset) is a wall
clock in the current zone, and the field holds the instant it names, aware UTC
(``from_wall_clock``). Every request model's ``datetime`` field is one
(``tests/unit/models/test_client_datetime_fields.py``).
"""

from datetime import datetime
from typing import Annotated

from pydantic import AfterValidator, BaseModel, BeforeValidator, ConfigDict

from core.models.enums.entity_enums import Domain
from core.utils.timestamp_helpers import from_wall_clock
from core.utils.zone_context import current_zone


def _read_client_datetime(value: datetime) -> datetime:
    """A client's datetime as its instant, aware UTC — an offset-less one read on
    the current zone's clock (the request's; the vault owner's in a sync).

    A value within its offset of the calendar's edge names no moment in UTC, and is
    refused as the field's own error.
    """
    try:
        return from_wall_clock(value, current_zone())
    except OverflowError as e:
        raise ValueError("the date is out of range") from e


#: A ``datetime`` a client supplies. An offset-less value names a moment on the
#: user's clock, not the server's, so it is read in the current zone; an aware value
#: names its own instant. Either is held as aware UTC, the form instants are stored in.
ClientDateTime = Annotated[datetime, AfterValidator(_read_client_datetime)]


def _require_subject_area(value: object) -> object:
    """Refuse a word that is no subject area, before the enum reads it.

    Run first so an unknown word and a system domain get the same answer: the list
    of what a category may be, and nothing the field refuses.
    """
    word = value.value if isinstance(value, Domain) else value
    allowed = [member.value for member in Domain.subject_areas()]
    if word not in allowed:
        raise ValueError(f"a category is one of: {', '.join(allowed)}")
    return value


#: The category of an entity: a subject area. A field with no choice holds ``None``.
Category = Annotated[Domain, BeforeValidator(_require_subject_area)]


class RequestBase(BaseModel):
    """
    Base class for all request models.

    Configures Pydantic V2 to automatically serialize enums, dates, and datetimes.
    Inherit from this instead of BaseModel for all request models.

    Example:
        class TaskCreateRequest(RequestBase):
            title: str = Field(min_length=1, max_length=200)
            due_date: date | None = None
            priority: Priority = Field(default=Priority.MEDIUM)
    """

    model_config = ConfigDict(
        # Pydantic V2 serializes enums, dates, and datetimes automatically
        # No explicit configuration needed for standard behavior
    )


class UpdateRequestBase(RequestBase):
    """
    Base class for update request models.

    Update requests typically have all optional fields.
    This base class provides consistent configuration.

    Example:
        class TaskUpdateRequest(UpdateRequestBase):
            title: str | None = None
            description: str | None = None
    """

    pass


class CreateRequestBase(RequestBase):
    """
    Base class for create request models.

    Create requests typically have required and optional fields with defaults.
    This base class provides consistent configuration.

    Example:
        class TaskCreateRequest(CreateRequestBase):
            title: str = Field(min_length=1, max_length=200)
            priority: Priority = Field(default=Priority.MEDIUM)
    """

    pass
