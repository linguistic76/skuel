"""
SKUEL Enums - Centralized Enumeration Types
============================================

This module provides unified access to all SKUEL enumerations.

Module Organization:
- entity_enums: EntityType, EntityStatus, ContentOrigin, Subsystem,
                Domain, NonEntityDomain, DomainIdentifier, AnalyticsDomain, AnalyticsPeriod,
                ContentScope, Context
- activity_enums: Priority, Confidence, ActivityType, dual-track assessment levels
- goal_enums: GoalType, GoalTimeframe, MeasurementType, HabitEssentiality
- habit_enums: HabitPolarity, HabitCategory, HabitDifficulty, CompletionStatus
- choice_enums: ChoiceType, ChoicePrincipleRelation
- event_enums: EventType, AttendanceStatus
- principle_enums: TriggerType, PrincipleCategory, PrincipleSource, PrincipleStrength, AlignmentLevel,
                   PrincipleLinkType
- user_entry_enums: SubmissionModality, ExerciseScope, EnrichmentMode, ProgressDepth, ReportPeriodKind,
                    ParseDoor, CheckboxVerdict
- pipeline: Pipeline, JeUse, ProcessingMode, ReportSource, ExchangeStatus, ExerciseStanding
- curriculum_enums: LpType, PublicationState, StepDifficulty
- lifepath_enums: ThemeCategory
- migration_enums: MigrationState
- scheduling_enums: RecurrencePattern, TimeOfDay, EnergyLevel
- learning_enums: MasteryImpact, LearningLevel, EducationalLevel, MasteryStatus, SubstanceBand, etc.
- metadata_enums: RelationshipType, Intent, Visibility, SystemConstants, etc.
- notification_enums: NotificationType
- askesis_enums: QueryComplexity, IntegrationSuccess, AggregationPeriod, RelevanceRing
- intelligence_enums: HubQuestion
- transcription_enums: BatchFileStatus, TranscriptionStatus
- interaction_enums: InteractionType, InteractionResult
- relationship_enums: ProficiencyLevel, KnowledgeRelevance

Usage:
    from core.models.enums import Priority, EntityStatus, EntityType
    from core.models.enums import EntityType, EntityStatus, ReportSource, ExerciseScope
"""

# Askesis enums - pedagogical companion interaction styles
# Activity enums - priority, confidence, calendar types, and assessment levels
from .activity_enums import (
    ActivitySortKey,
    ActivityType,
    Confidence,
    ConsistencyLevel,
    DecisionQualityLevel,
    DualTrackDimension,
    EngagementLevel,
    EngagementState,
    MasteryLevel,
    Priority,
    ProductivityLevel,
    ProgressLevel,
    priority_sort_order,
)
from .askesis_enums import AggregationPeriod, IntegrationSuccess, QueryComplexity, RelevanceRing

# Choice enums
from .choice_enums import ChoicePrincipleRelation, ChoiceType

# Curriculum enums - learning path and step classification
from .curriculum_enums import LpType, PublicationState, StepDifficulty

# Entity enums - core identity, lifecycle, and domain classification
from .entity_enums import (
    AnalyticsDomain,
    AnalyticsPeriod,
    ContentOrigin,
    ContentScope,
    Context,
    Domain,
    DomainIdentifier,
    EntityStatus,
    EntityType,
    NonEntityDomain,
    Subsystem,
)

# Event enums - event domain classification
from .event_enums import AttendanceStatus, EventType

# Goal enums
from .goal_enums import GoalTimeframe, GoalType, HabitEssentiality, MeasurementType

# Habit enums
from .habit_enums import CompletionStatus, HabitCategory, HabitDifficulty, HabitPolarity

# Intelligence enums - the hub methods' questions (the Insights cards)
from .intelligence_enums import HubQuestion

# Interaction enums - learning-loop event records
from .interaction_enums import InteractionResult, InteractionType

# Learning enums - education, knowledge, and mastery tracking
from .learning_enums import (
    AssessmentOutcome,
    ContentType,
    EducationalLevel,
    FeedbackCategory,
    KuComplexity,
    LearningLevel,
    MasteryImpact,
    MasteryStatus,
    RevisionBasis,
    RevisionTurnIn,
    SELCategory,
    SubstanceBand,
    TurnInRefusal,
)

# Life path enums
from .lifepath_enums import ThemeCategory

# Metadata enums - relationships, UI, search, and system configuration
from .metadata_enums import (
    CacheStrategy,
    ConversationState,
    ErrorSeverity,
    GuidanceMode,
    HealthStatus,
    IndexReadAudience,
    Intent,
    MessageRole,
    Personality,
    RelationshipType,
    ResponseTone,
    SearchVisibility,
    SeverityLevel,
    SystemConstants,
    TrendDirection,
    Visibility,
)

# Data migration state (the graph's :MigrationRecord)
from .migration_enums import MigrationState

# Neo4j labels - single source of truth for node labels
from .neo_labels import NeoLabel

# Notification kinds — what a bell rings about (Submit & Share arc R10)
from .notification_enums import NotificationType

# Pipeline + ReportSource (ADR-054) — replaces ProcessorType; JeUse scopes je_pro files;
# ProcessingMode drives the journals upload doors (ADR-073); ExchangeStatus is the
# derived per-exercise GradeBook line status (feedback-loop UX arc 2); ExerciseStanding is
# the exercise lists' pill, derived from the same rule
from .pipeline import (
    ExchangeStatus,
    ExerciseStanding,
    JeUse,
    Pipeline,
    ProcessingMode,
    ReportSource,
)

# Principle enums
from .principle_enums import (
    AlignmentLevel,
    PrincipleCategory,
    PrincipleLinkType,
    PrincipleSource,
    PrincipleStrength,
    TriggerType,
)

# Relationship-property enums
from .relationship_enums import KnowledgeRelevance, ProficiencyLevel

# Scheduling enums - time, recurrence, and energy management
from .scheduling_enums import (
    EnergyLevel,
    RecurrencePattern,
    TimeOfDay,
)

# Transcription enums
from .transcription_enums import BatchFileStatus, TranscriptionStatus

# User entry enums - processing and scheduling (renamed from submissions_enums)
from .user_entry_enums import (
    CheckboxVerdict,
    EnrichmentMode,
    ExerciseScope,
    ParseDoor,
    ProgressDepth,
    ReportPeriodKind,
    SubmissionModality,
)

# User enums - roles, health scoring, and account management
from .user_enums import (
    ContextHealthScore,
    GroupMemberRole,
    JournalMode,
    JournalTier,
    UserRole,
)

__all__ = [
    "ActivitySortKey",
    "ActivityType",
    "AggregationPeriod",
    "AlignmentLevel",
    "AssessmentOutcome",
    "RevisionBasis",
    "RevisionTurnIn",
    "TurnInRefusal",
    "AnalyticsDomain",
    "AnalyticsPeriod",
    "BatchFileStatus",
    "CacheStrategy",
    "ChoicePrincipleRelation",
    "ChoiceType",
    "CompletionStatus",
    "Confidence",
    "ConsistencyLevel",
    "ContentOrigin",
    "ContentScope",
    "ContentType",
    "Context",
    "ContextHealthScore",
    "ConversationState",
    "DecisionQualityLevel",
    "DualTrackDimension",
    "Domain",
    "DomainIdentifier",
    "EducationalLevel",
    "FeedbackCategory",
    "CheckboxVerdict",
    "EnrichmentMode",
    "EngagementLevel",
    "EngagementState",
    "EnergyLevel",
    "EntityStatus",
    "ExchangeStatus",
    "ExerciseStanding",
    "EntityType",
    "ErrorSeverity",
    "AttendanceStatus",
    "EventType",
    "GoalTimeframe",
    "GoalType",
    "GuidanceMode",
    "HabitCategory",
    "HabitDifficulty",
    "HabitEssentiality",
    "HabitPolarity",
    "HealthStatus",
    "IntegrationSuccess",
    "Intent",
    "HubQuestion",
    "InteractionResult",
    "InteractionType",
    "JournalMode",
    "JournalTier",
    "JeUse",
    "KnowledgeRelevance",
    "KuComplexity",
    "LearningLevel",
    "LpType",
    "MasteryImpact",
    "MasteryLevel",
    "MasteryStatus",
    "MeasurementType",
    "MessageRole",
    "NeoLabel",
    "NotificationType",
    "NonEntityDomain",
    "Personality",
    "Pipeline",
    "ProcessingMode",
    "ReportSource",
    "PrincipleCategory",
    "PrincipleLinkType",
    "PrincipleSource",
    "PrincipleStrength",
    "Priority",
    "priority_sort_order",
    "ProficiencyLevel",
    "TriggerType",
    "QueryComplexity",
    "RelevanceRing",
    "ProductivityLevel",
    "ParseDoor",
    "ProgressDepth",
    "ReportPeriodKind",
    "ProgressLevel",
    "ExerciseScope",
    "RecurrencePattern",
    "RelationshipType",
    "ResponseTone",
    "SELCategory",
    "SearchVisibility",
    "IndexReadAudience",
    "SubmissionModality",
    "SeverityLevel",
    "PublicationState",
    "StepDifficulty",
    "SubstanceBand",
    "Subsystem",
    "SystemConstants",
    "ThemeCategory",
    "MigrationState",
    "TimeOfDay",
    "TranscriptionStatus",
    "TrendDirection",
    "GroupMemberRole",
    "UserRole",
    "Visibility",
]
