"""
Interaction - User Interaction Contract Domain Model
=====================================================

Frozen dataclass for situated learning-loop events (EntityType.INTERACTION).
Records who did what, to which target, in which curriculum context, with what result.

This is the 22nd entity type in SKUEL. It materialises the "User Interaction
Contract" design concept: a first-class, graph-queryable record of every
meaningful user-curriculum interaction.

Learning context at interaction time — the critical gap this fills:
    UserEntry records WHAT was submitted but not WHERE in the curriculum
    the user was when they submitted. Interaction bridges that gap, enabling
    ZPD and Askesis to reason about situated learning events.

Hierarchy:
    Entity (~19 fields)
    └── UserOwnedEntity(Entity) +2 fields (user_uid, priority)
        └── Interaction(UserOwnedEntity) +6 fields

Graph relationships:
    (Interaction)-[:RECORDS]->(UserEntry | ...)            source artifact
    (Interaction)-[:INTERACTION_DURING]->(PathStep)        curriculum context
    (Interaction)-[:INTERACTION_WITHIN]->(LearningPath)    path context

Written by the app as a learner works (``InteractionService``). No vault syncs
one: both refuse a ``type: interaction`` file (``vault_policy.APP_RECORDED_TYPES``).

See: /home/mike/0bsidian/0design/layers - architecture 0.md
"""

from __future__ import annotations

from dataclasses import dataclass

from core.models.enums.entity_enums import EntityType
from core.models.enums.interaction_enums import InteractionResult, InteractionType
from core.models.user_owned_entity import UserOwnedEntity


@dataclass(frozen=True, kw_only=True)
class Interaction(UserOwnedEntity, entity_type=EntityType.INTERACTION):
    """
    Immutable domain model for situated learning-loop events (EntityType.INTERACTION).

    An Interaction records a meaningful user-curriculum event with its full context:
    who (user_uid), what (interaction_type + target_uid), where in the curriculum
    (context_path_step_uid + context_learning_path_uid), and the outcome (result_status).

    Fields (6 interaction-specific):
    - interaction_type:           What kind of interaction (EXERCISE_SUBMISSION, KU_VIEW, ...)
    - target_uid:                 UID of the entity being interacted with (exercise, ps, ku, ...)
    - context_path_step_uid:      PathStep the user was studying when this occurred (nullable)
    - context_learning_path_uid:  LearningPath the user was enrolled in (nullable)
    - source_entity_uid:          UID of the artifact this interaction created (nullable)
    - result_status:              What happened as a result (PENDING, REPORT_GENERATED, ...)
    """

    # =========================================================================
    # INTERACTION-SPECIFIC FIELDS (6)
    # =========================================================================

    interaction_type: InteractionType = InteractionType.EXERCISE_SUBMISSION
    # What kind of interaction this records.

    target_uid: str = ""
    # UID of the entity being interacted with.
    # For EXERCISE_SUBMISSION: the Exercise UID (ex.body-check-30s).
    # For KU_VIEW: the Ku UID. For PATH_STEP_COMPLETION: the PathStep UID.

    context_path_step_uid: str | None = None
    # PathStep the user was actively studying at interaction time.
    # Captured from UserContext.current_ps_uids at submission moment.

    context_learning_path_uid: str | None = None
    # LearningPath the user was enrolled in at interaction time.
    # Captured from UserContext.current_learning_path_uid.

    source_entity_uid: str | None = None
    # UID of the artifact this interaction generated or relates to.
    # For EXERCISE_SUBMISSION: the UserEntry UID (back-pointer, ADR-054).

    result_status: InteractionResult = InteractionResult.PENDING
    # What happened as a result of this interaction.
    # Updated by the submission processing pipeline when a report is generated.

    # =========================================================================
    # METHODS
    # =========================================================================

    def is_exercise_submission(self) -> bool:
        """Check if this records an exercise submission interaction."""
        return self.interaction_type == InteractionType.EXERCISE_SUBMISSION

    def has_curriculum_context(self) -> bool:
        """Check if this interaction has PathStep or LearningPath context."""
        return self.context_path_step_uid is not None or self.context_learning_path_uid is not None
