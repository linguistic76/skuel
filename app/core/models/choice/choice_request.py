"""
Choice Request Models
======================

Pydantic models for the Choice Activity Domain API boundaries.

See: /docs/architecture/ENTITY_TYPE_ARCHITECTURE.md
"""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from core.constants import ChoiceReviewLimits, SatisfactionScale
from core.models.choice.choice_update_intent import ChoiceUpdateIntent
from core.models.enums import Priority
from core.models.enums.choice_enums import ChoicePrincipleRelation, ChoiceType
from core.models.request_base import (
    Category,
    ClientDateTime,
    CreateRequestBase,
    UpdateRequestBase,
)
from core.models.update_contracts import WhenSet

# =============================================================================
# NESTED REQUEST MODELS (used by create requests)
# =============================================================================


class ChoiceOptionRequest(BaseModel):
    """One option of a choice: nested in a create request, or the body of the add-option
    door (``POST /api/choices/{uid}/options``, JSON or the choice page's form).

    A form posts a blank description as ``None`` (``parse_form_body``); the option is
    stored with ``""`` either way (``ConversionServiceV2.choice_option_from_request``).
    """

    title: str = Field(min_length=1, max_length=200, description="Option title")
    description: str | None = Field(default=None, max_length=1000, description="Option description")
    feasibility_score: float = Field(default=0.5, ge=0.0, le=1.0)
    risk_level: float = Field(default=0.5, ge=0.0, le=1.0)
    potential_impact: float = Field(default=0.5, ge=0.0, le=1.0)
    resource_requirement: float = Field(default=0.5, ge=0.0, le=1.0)
    estimated_duration: int | None = Field(default=None, ge=1, description="Duration in minutes")
    dependencies: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)


# =============================================================================
# CREATE / UPDATE REQUESTS
# =============================================================================


class ChoiceCreateRequest(CreateRequestBase):
    """Create a Choice entity (a decision you make)."""

    title: str = Field(min_length=1, max_length=200, description="Choice title")
    description: str = Field(min_length=1, max_length=1000, description="Choice description")

    # Decision characteristics
    choice_type: ChoiceType = Field(default=ChoiceType.MULTIPLE, description="Choice type")
    domain: Category | None = Field(default=None, description="Category (a subject area)")
    decision_context: str | None = Field(
        default=None,
        max_length=1000,
        description="Circumstance forcing the decision (not the rationale for the option chosen)",
    )
    decision_deadline: ClientDateTime | None = Field(default=None, description="Decision deadline")
    decision_criteria: list[str] = Field(default_factory=list, description="Criteria for deciding")
    constraints: list[str] = Field(default_factory=list, description="Constraints")
    stakeholders: list[str] = Field(default_factory=list, description="Stakeholders")

    # Options
    options: list[ChoiceOptionRequest] = Field(
        default_factory=list, description="Available options"
    )

    # Organization
    priority: Priority = Field(default=Priority.MEDIUM, description="Choice priority")
    tags: list[str] = Field(default_factory=list, description="Tags")

    # Cross-domain relationships
    informed_by_knowledge_uids: list[str] = Field(
        default_factory=list, description="KU UIDs informing this choice"
    )


class ChoiceUpdateRequest(UpdateRequestBase):
    """Update a Choice entity."""

    title: str | None = Field(
        default=None, min_length=1, max_length=200, description="Choice title"
    )
    description: str | None = Field(
        default=None, min_length=1, max_length=1000, description="Choice description"
    )
    choice_type: ChoiceType | None = Field(default=None, description="Choice type")
    domain: Category | None = Field(default=None, description="Category (a subject area)")
    decision_context: str | None = Field(
        default=None,
        max_length=1000,
        description="Circumstance forcing the decision (not the rationale for the option chosen)",
    )
    decision_deadline: ClientDateTime | None = Field(default=None, description="Decision deadline")
    decision_criteria: list[str] | None = Field(default=None, description="Criteria for deciding")
    constraints: list[str] | None = Field(default=None, description="Constraints")
    stakeholders: list[str] | None = Field(default=None, description="Stakeholders")
    completed_at: ClientDateTime | None = Field(
        default=None,
        description="When the choice was completed (explicit stamp; None clears it on reopen)",
    )
    priority: Priority | None = Field(default=None, description="Choice priority")
    tags: list[str] | None = Field(default=None, description="Tags")

    def to_intent(self) -> ChoiceUpdateIntent:
        """Build the typed ``ChoiceUpdateIntent`` (ADR-066) from explicitly-set fields.

        Only fields the caller actually provided (``model_fields_set``) become non-``UNSET``,
        so the intent carries a true partial patch: an absent field is left untouched, a
        field explicitly set to ``None`` is an explicit clear. Enum fields (choice_type,
        domain, priority) are lowered to their string value to match the persistence
        boundary.

        ``ChoiceUpdateRequest`` carries no cross-domain edge fields, so there is nothing to
        drop — the create-only ``informed_by_knowledge_uids`` edge lives on
        ``ChoiceCreateRequest``, not here.
        """
        when_set = WhenSet(self)

        return ChoiceUpdateIntent(
            title=when_set("title", self.title),
            description=when_set("description", self.description),
            choice_type=when_set(
                "choice_type", self.choice_type.value if self.choice_type is not None else None
            ),
            domain=when_set("domain", self.domain.value if self.domain is not None else None),
            decision_context=when_set("decision_context", self.decision_context),
            decision_deadline=when_set("decision_deadline", self.decision_deadline),
            decision_criteria=when_set("decision_criteria", self.decision_criteria),
            constraints=when_set("constraints", self.constraints),
            stakeholders=when_set("stakeholders", self.stakeholders),
            completed_at=when_set("completed_at", self.completed_at),
            priority=when_set(
                "priority", self.priority.value if self.priority is not None else None
            ),
            tags=when_set("tags", self.tags),
        )


class ChoiceEvaluationRequest(BaseModel):
    """The body of the outcome door (``POST /api/choices/{uid}/outcome``): how a decided
    choice turned out.

    The page's form posts the lessons as one textarea, one lesson per line;
    ``parse_body`` splits it into the list.
    """

    satisfaction_score: int = Field(
        ...,
        ge=SatisfactionScale.LOWEST,
        le=SatisfactionScale.HIGHEST,
        description=(
            "How satisfied the learner is with how it turned out "
            f"({SatisfactionScale.LOWEST}-{SatisfactionScale.HIGHEST})"
        ),
    )
    actual_outcome: str = Field(..., min_length=1, max_length=1000, description="What happened")
    lessons_learned: list[str] = Field(default_factory=list, description="Lessons learned")


class ChoiceDecisionRequest(BaseModel):
    """The body of the decision door (``POST /api/choices/{uid}/decide``).

    The decision is stamped when it is made, so the request carries no time.
    ``confidence`` is how sure the learner is, stored on the choice as
    ``decision_confidence``. Unstated, it is None and nothing is stored: no level
    stands in for one the learner did not give.
    """

    selected_option_uid: str = Field(..., min_length=1, description="UID of selected option")
    decision_rationale: str | None = Field(
        default=None, max_length=1000, description="Rationale for decision"
    )
    confidence: float | None = Field(
        default=None, ge=0.0, le=1.0, description="How sure the learner is (0.0-1.0)"
    )


class ChoicePrincipleLinkRequest(BaseModel):
    """The body of the choice page's principle door (``POST /api/choices/{uid}/principles``,
    JSON or the page's form): one of the caller's principles and the list it goes in."""

    principle_uid: str = Field(..., min_length=1, description="UID of the caller's principle")
    relation: ChoicePrincipleRelation = Field(
        ..., description="Whether the principle informed the choice or the choice went against it"
    )


class ChoicePrincipleUidRequest(BaseModel):
    """The body of the choice page's principle removal door
    (``POST /api/choices/{uid}/principles/unlink``)."""

    principle_uid: str = Field(..., min_length=1, description="UID of the principle to remove")


class ChoiceReviewRequest(BaseModel):
    """The body of the choice page's review door (``POST /api/choices/{uid}/reviews``,
    JSON or the page's form): the note of one review.

    The note is read with each line break as one character (a form posts a break as
    two), trimmed at both ends, and refused when nothing is left, when it is longer
    than ``ChoiceReviewLimits.NOTE_MAX_LENGTH`` characters, or when it holds a NUL
    character, which a page cannot show. A refusal names the rule and never the
    text: a note is the learner's own words.
    """

    model_config = ConfigDict(hide_input_in_errors=True)

    note: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True,
            min_length=1,
            max_length=ChoiceReviewLimits.NOTE_MAX_LENGTH,
        ),
    ] = Field(..., description="What the learner wrote of this review")

    @field_validator("note", mode="before")
    @classmethod
    def _as_the_page_can_show_it(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        if "\x00" in value:
            raise ValueError("a note holds no NUL character")
        return value.replace("\r\n", "\n").replace("\r", "\n")
