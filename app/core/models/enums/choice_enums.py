"""
Choice Enums - Decision Type Classification
=============================================

Enums for choice/decision type classification, and for how a principle relates to a
choice.
"""

from enum import StrEnum


class ChoiceType(StrEnum):
    """
    Type of decision being made.

    Determines the decision framework and option evaluation approach.
    """

    BINARY = "binary"
    MULTIPLE = "multiple"
    RANKING = "ranking"
    ALLOCATION = "allocation"
    STRATEGIC = "strategic"
    OPERATIONAL = "operational"


class ChoicePrincipleRelation(StrEnum):
    """How one of the owner's principles relates to one of their choices.

    A choice holds at most one of the two to a principle: the choice page lists each
    principle under one heading, and adding it to the other moves it.
    """

    INFORMED_BY = "informed_by"  # the principle informed the choice
    WENT_AGAINST = "went_against"  # the choice went against the principle
