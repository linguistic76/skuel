"""
SKUEL Activity DSL Parser
=========================

Parses Activity Lines from journal text into structured entities with **type-safe contexts**.

The DSL transforms freeform journal input into SKUEL's domain architecture:

**Activity Domains (6):**
- Tasks: One-time actions with deadlines
- Habits: Recurring behaviors to build
- Goals: Outcomes to achieve
- Events: Scheduled appointments/meetings
- Principles: Values/beliefs to embody
- Choices: Decisions to make

**Curriculum Domains (3):**
- KnowledgeUnit (ku): Atomic unit of knowledge content
- PathStep (ls): Single step in a learning journey
- LearningPath (lp): Complete learning sequence

**Non-Entity Domains:**
- Finance: Money matters (expenses/income)
- Calendar: Scheduled activity views

**+1 - The Destination:**
- LifePath: Ultimate life goal alignment

This is the bridge from "user speaks/writes" to "structured action".

**DSL Syntax (v0.6 - closed 13-value vocabulary, non-empty description):**

```markdown
- [ ] Description @context(task) @when(2025-11-27T09:30) @priority(1) @duration(90m) @energy(focus) @ku(ku.sel.mindfulness) @link(goal:goal.health.strong-body)
```

(One physical line — the parser handles each line independently.)

**Required:** `@context()` - determines entity type (uses EntityType or NonEntityDomain enums)
**Optional:** All other tags

**Type Safety:**

The `@context()` tag values are now parsed to `EntityType` or `NonEntityDomain` enum values, providing:
- Compile-time verification of valid context values
- IDE autocomplete for entity types
- Exhaustiveness checking in pattern matching
- Clear error messages for invalid context strings
"""

import re
from dataclasses import dataclass, field
from datetime import date, datetime, time
from typing import Any

from core.models.enums.entity_enums import EntityType, NonEntityDomain
from core.models.enums.user_entry_enums import ParseDoor
from core.ports.vault_bridge_protocol import VAULT_ID_RE
from core.utils.logging import get_logger
from core.utils.result_simplified import Errors, Result

# DSL-specific aliases that map user-facing context strings to EntityType/NonEntityDomain.
# EntityType.from_string() handles most aliases (e.g. "ku" -> KU, "ps" -> PATH_STEP),
# but DSL accepts some compound forms not in the EntityType alias table.
_DSL_CONTEXT_ALIASES: dict[str, EntityType | NonEntityDomain] = {
    "learningstep": EntityType.PATH_STEP,
    "learningpath": EntityType.LEARNING_PATH,
    "life_path": EntityType.LIFE_PATH,
}

# The DSL's sanctioned @context vocabulary ("shorten the menu", 2026-07-10):
# the 12 domain types a person can capture in a note, plus the learning
# modifier. EntityType/NonEntityDomain hold 29 values, but the rest are
# system-side records (reports, templates, forms, interactions) a journal
# line can never mean — resolving them here would let lines parse and then
# silently create nothing. See DSL_SPECIFICATION § @context types.
_DSL_CONTEXT_VOCABULARY: frozenset[EntityType | NonEntityDomain] = frozenset(
    {
        EntityType.TASK,
        EntityType.HABIT,
        EntityType.GOAL,
        EntityType.EVENT,
        EntityType.PRINCIPLE,
        EntityType.CHOICE,
        EntityType.KU,
        EntityType.PATH_STEP,
        EntityType.LEARNING_PATH,
        EntityType.LIFE_PATH,
        NonEntityDomain.FINANCE,
        NonEntityDomain.CALENDAR,
        NonEntityDomain.LEARNING,
    }
)

#: Contexts a line may name but never create from: curriculum is authored in
#: the content vault (ADR-091 S8). The extractor reports such a line, and the
#: LLM bridge never emits one.
VAULT_AUTHORED_CONTEXTS: frozenset[EntityType | NonEntityDomain] = frozenset(
    {EntityType.KU, EntityType.PATH_STEP, EntityType.LEARNING_PATH}
)


def resolve_context_value(value: str) -> EntityType | NonEntityDomain | None:
    """Resolve one ``@context()`` value (a name or an alias) to its enum member.

    DSL aliases first (``learningstep``), then ``EntityType`` and ``NonEntityDomain``.
    Returns ``None`` for a value neither resolves; whether the member is in the
    DSL vocabulary is the caller's check.
    """
    v = value.strip().lower()
    resolved: EntityType | NonEntityDomain | None = _DSL_CONTEXT_ALIASES.get(v)
    if resolved is None:
        resolved = EntityType.from_string(v)
    if resolved is None:
        resolved = NonEntityDomain.from_string(v)
    return resolved


# ============================================================================
# PARSED ACTIVITY LINE (Intermediate Representation)
# ============================================================================


@dataclass
class ParsedActivityLine:
    """
    Intermediate representation of a parsed Activity Line.

    This is the output of the parser - a structured representation
    that can be converted to domain-specific entities (Task, Habit, etc.).

    **Type Safety:**

    The `contexts` field uses `list[EntityType | NonEntityDomain]` instead of `list[str]`,
    providing compile-time verification of valid entity types. This means:

    - `EntityType.TASK in contexts` instead of `"task" in contexts`
    - Invalid context strings are caught during parsing, not at entity creation
    - IDE autocomplete shows all valid EntityType/NonEntityDomain values

    **Fields:**

    All fields are optional except `description` and `contexts`.

    Attributes:
        description: Human-readable activity description
        contexts: List of EntityType/NonEntityDomain values from @context() tag (type-safe)
        when: Optional datetime from @when() tag
        scheduled_date: Optional scheduled date from the obsidian-tasks ⏳ marker
        completion_date: Optional done date from the obsidian-tasks ✅ marker
        duration_minutes: Optional duration in minutes from @duration() tag
        repeat_pattern: Optional repeat configuration from @repeat() tag
        priority: Optional priority 1-5 from @priority() tag
        energy_states: List of energy states from @energy() tag
        extra_tags: Free-form tags from the obsidian-tasks adapter (#tag, period:{kind})
        primary_ku: Optional primary KnowledgeUnit UID from @ku() tag
        links: List of graph links from @link() tag
        source_file: Optional source file path for tracking
        source_line: Optional line number in source
        raw_line: The line as the dedup digest sees it — verbatim for a DSL
            line; for an obsidian-tasks checkbox line the adapter's normalised
            form (checkbox canonicalised, 🆔 stripped, whitespace collapsed)
        verbatim_line: The line exactly as it stands in the file, 🆔 token
            included — the ``EXTRACTED_FROM.source_line`` base (ADR-070)
        door: Which door parsed the line — ``ParseDoor.DSL`` (``@context()``)
            or ``ParseDoor.OBSIDIAN_TASKS`` (the checkbox adapter); one
            vocabulary per line, DSL_USAGE_GUIDE § The Parse Contract
        is_checked: Whether checkbox is checked ([x] vs [ ])
        tag_warnings: Dropped-tag-value reports (written tag, unparseable value)

    Example:
        ```python
        activity = ParsedActivityLine(
            description="Call mom",
            contexts=[EntityType.TASK],
            priority=1,
        )

        # Type-safe context checking
        if EntityType.TASK in activity.contexts:
            create_task(activity)

        # Or use helper methods
        if activity.is_task():
            create_task(activity)
        ```

    See Also:
        - EntityType: Enum defining Ku-based context values
        - NonEntityDomain: Enum defining non-Entity context values (Finance, Calendar, Learning)
        - ActivityDSLParser: Parser that creates ParsedActivityLine instances
    """

    # Core content
    description: str
    contexts: list[
        EntityType | NonEntityDomain
    ]  # Type-safe: [EntityType.TASK], [EntityType.HABIT, NonEntityDomain.LEARNING]

    # Temporal
    when: datetime | None = None  # @when(2025-11-27T09:30)
    # Did the author write a clock time, or only a date? A date-only @when is
    # represented as midnight, indistinguishable from a deliberate 00:00 — so a
    # consumer inferring a time of day from ``when.hour`` must check this first
    # rather than reading late-night intent into a bare date.
    when_has_clock_time: bool = False
    scheduled_date: date | None = None  # obsidian-tasks ⏳ scheduled date
    completion_date: date | None = None  # obsidian-tasks ✅ done date (checked lines)
    duration_minutes: int | None = None  # @duration(90m)
    repeat_pattern: dict[str, Any] | None = None  # @repeat(daily)

    # Importance
    priority: int | None = None  # @priority(1) - 1=highest, 5=lowest

    # Energy/behavioral
    energy_states: list[str] = field(default_factory=list)  # @energy(focus,creative)
    # Free-form tags from the obsidian-tasks adapter (#tag, period:{kind}); the
    # @context DSL leaves this empty, so behavior is unchanged there.
    extra_tags: list[str] = field(default_factory=list)

    # Knowledge graph connections
    primary_ku: str | None = None  # @ku(ku.sel.mindfulness)
    links: list[dict[str, str]] = field(default_factory=list)  # @link(goal:<stored uid>)

    # Source tracking
    source_file: str | None = None
    source_line: int | None = None
    raw_line: str | None = None
    # The line verbatim — what SKUEL last saw of it. Stored on the provenance
    # edge as ``source_line`` so a later sync can tell which fields the vault
    # side changed (ADR-070 Decision 3's three-way merge). ``raw_line`` cannot
    # serve: for checkbox lines it is the dedup-normalised form, which
    # collapses ``[x]`` to ``[ ]`` and drops the 🆔.
    verbatim_line: str | None = None
    # Which door parsed the line. The obsidian-tasks metadata vocabulary
    # (📅 / ⏳ / priority emoji / #tags) is interpreted only on an
    # obsidian-tasks line; on a DSL line it is literal text — so a consumer
    # that acts on those fields (the vault reconciler) reads them from that
    # door only. The default is the DSL door, whose parser constructs the
    # line without naming it.
    door: ParseDoor = ParseDoor.DSL

    # Checkbox state
    is_checked: bool = False  # [x] vs [ ]

    # obsidian-tasks 🆔 join key (ADR-070); None for @context() DSL lines.
    vault_id: str | None = None

    # Dropped-tag-value reports: a tag that was written but whose value did
    # not parse (@when(Friday), @priority(99), @duration(10), @repeat(yearly))
    # degrades softly — line kept, value dropped. The drop is recorded here so
    # extraction can surface it in the run summary instead of leaving it in
    # server logs only. USER-TYPED lines only, by consumer contract: the
    # suggestions flow ignores this field, and the extractor exempts
    # bridge-generated lines — bridge tags are deliberately loose
    # (@when(Friday)) and not the user's values to fix.
    tag_warnings: list[str] = field(default_factory=list)

    # ========================================================================
    # ACTIVITY DOMAINS (7) - Type-Safe Checks
    # ========================================================================

    def is_task(self) -> bool:
        """
        Check if this is a task activity.

        Returns:
            True if EntityType.TASK is in contexts
        """
        return EntityType.TASK in self.contexts

    def is_habit(self) -> bool:
        """
        Check if this is a habit activity.

        Returns:
            True if EntityType.HABIT is in contexts
        """
        return EntityType.HABIT in self.contexts

    def is_goal(self) -> bool:
        """
        Check if this is a goal activity.

        Returns:
            True if EntityType.GOAL is in contexts
        """
        return EntityType.GOAL in self.contexts

    def is_event(self) -> bool:
        """
        Check if this is an event activity.

        Returns:
            True if EntityType.EVENT is in contexts
        """
        return EntityType.EVENT in self.contexts

    def is_learning(self) -> bool:
        """
        Check if this is a learning activity.

        Returns:
            True if NonEntityDomain.LEARNING is in contexts
        """
        return NonEntityDomain.LEARNING in self.contexts

    def is_principle(self) -> bool:
        """
        Check if this is a principle activity.

        Returns:
            True if EntityType.PRINCIPLE is in contexts
        """
        return EntityType.PRINCIPLE in self.contexts

    def is_choice(self) -> bool:
        """
        Check if this is a choice/decision activity.

        Returns:
            True if EntityType.CHOICE is in contexts
        """
        return EntityType.CHOICE in self.contexts

    def is_finance(self) -> bool:
        """
        Check if this is a finance/expense activity.

        Returns:
            True if NonEntityDomain.FINANCE is in contexts
        """
        return NonEntityDomain.FINANCE in self.contexts

    # ========================================================================
    # CURRICULUM DOMAINS (3) - Type-Safe Checks
    # ========================================================================

    def is_ku(self) -> bool:
        """Check if this is a KU (atomic knowledge unit) activity."""
        return EntityType.KU in self.contexts

    def is_path_step(self) -> bool:
        """Check if this is a PathStep activity."""
        return EntityType.PATH_STEP in self.contexts

    def is_lp(self) -> bool:
        """
        Check if this is a LearningPath activity.

        Returns:
            True if EntityType.LEARNING_PATH is in contexts
        """
        return EntityType.LEARNING_PATH in self.contexts

    # ========================================================================
    # META DOMAINS - Type-Safe Checks
    # ========================================================================

    def is_calendar(self) -> bool:
        """
        Check if this is a Calendar activity.

        Returns:
            True if NonEntityDomain.CALENDAR is in contexts
        """
        return NonEntityDomain.CALENDAR in self.contexts

    # ========================================================================
    # THE DESTINATION (+1) - Type-Safe Check
    # ========================================================================

    def is_lifepath(self) -> bool:
        """
        Check if this is a LifePath alignment activity.

        Returns:
            True if EntityType.LIFE_PATH is in contexts
        """
        return EntityType.LIFE_PATH in self.contexts

    @property
    def context_values(self) -> list[str]:
        """
        Get context values as strings (for serialization/logging).

        This provides backward compatibility for code that expects string contexts.

        Returns:
            List of context string values (e.g., ["task", "learning"])
        """
        return [ctx.value for ctx in self.contexts]

    # ========================================================================
    # LINK EXTRACTION METHODS
    # ========================================================================

    def get_linked_goals(self) -> list[str]:
        """Get goal UIDs from @link() tags."""
        return [link["id"] for link in self.links if link.get("type") == EntityType.GOAL.value]

    def get_linked_principles(self) -> list[str]:
        """Get principle UIDs from @link() tags."""
        return [link["id"] for link in self.links if link.get("type") == EntityType.PRINCIPLE.value]

    def get_linked_knowledge(self) -> list[str]:
        """Get all knowledge UIDs (primary + linked)."""
        uids = []
        if self.primary_ku:
            uids.append(self.primary_ku)
        uids.extend(
            [
                link["id"]
                for link in self.links
                if link.get("type") in (EntityType.PATH_STEP.value, EntityType.KU.value)
            ]
        )
        return uids

    def get_amount(self) -> float | None:
        """
        Extract amount from description for finance activities.

        Looks for patterns like: $50, $100.50, 50 USD, etc.
        """
        # Match patterns: $50, $100.50, 50.00
        pattern = r"\$?([\d,]+\.?\d*)"
        match = re.search(pattern, self.description)
        if match:
            try:
                # Remove commas and convert to float
                amount_str = match.group(1).replace(",", "")
                return float(amount_str)
            except ValueError:
                return None
        return None


# ============================================================================
# PARSER RESULT (Batch)
# ============================================================================


@dataclass
class ParsedJournal:
    """
    Result of parsing a full journal entry.

    Contains all parsed activity lines plus metadata.

    Attributes:
        activities: List of ParsedActivityLine instances with type-safe contexts
        total_lines: Total number of lines in the source text
        activity_lines_found: Number of lines successfully parsed as activities
        parse_errors: List of error messages for failed parses
        source_file: Optional source file path
    """

    activities: list[ParsedActivityLine]

    # Statistics
    total_lines: int = 0
    activity_lines_found: int = 0
    parse_errors: list[str] = field(default_factory=list)

    # Source
    source_file: str | None = None

    # ========================================================================
    # ACTIVITY DOMAINS (7) - Filtered Accessors
    # ========================================================================

    def get_tasks(self) -> list[ParsedActivityLine]:
        """Get all task activities."""
        return [a for a in self.activities if a.is_task()]

    def get_habits(self) -> list[ParsedActivityLine]:
        """Get all habit activities."""
        return [a for a in self.activities if a.is_habit()]

    def get_goals(self) -> list[ParsedActivityLine]:
        """Get all goal activities."""
        return [a for a in self.activities if a.is_goal()]

    def get_events(self) -> list[ParsedActivityLine]:
        """Get all event activities."""
        return [a for a in self.activities if a.is_event()]

    def get_principles(self) -> list[ParsedActivityLine]:
        """Get all principle activities."""
        return [a for a in self.activities if a.is_principle()]

    def get_choices(self) -> list[ParsedActivityLine]:
        """Get all choice/decision activities."""
        return [a for a in self.activities if a.is_choice()]

    def get_finances(self) -> list[ParsedActivityLine]:
        """Get all finance/expense activities."""
        return [a for a in self.activities if a.is_finance()]

    # ========================================================================
    # CURRICULUM DOMAINS (3) - Filtered Accessors
    # ========================================================================

    def get_knowledge_units(self) -> list[ParsedActivityLine]:
        """Get all KnowledgeUnit activities."""
        return [a for a in self.activities if a.is_ku()]

    def get_path_steps(self) -> list[ParsedActivityLine]:
        """Get all PathStep activities."""
        return [a for a in self.activities if a.is_path_step()]

    def get_learning_paths(self) -> list[ParsedActivityLine]:
        """Get all LearningPath activities."""
        return [a for a in self.activities if a.is_lp()]

    # ========================================================================
    # META DOMAINS - Filtered Accessors
    # ========================================================================

    def get_calendar_items(self) -> list[ParsedActivityLine]:
        """Get all Calendar activities."""
        return [a for a in self.activities if a.is_calendar()]

    # ========================================================================
    # THE DESTINATION (+1) - Filtered Accessor
    # ========================================================================

    def get_lifepath_items(self) -> list[ParsedActivityLine]:
        """Get all LifePath alignment activities."""
        return [a for a in self.activities if a.is_lifepath()]


# ============================================================================
# DSL PARSER
# ============================================================================


class ActivityDSLParser:
    """
    Parser for SKUEL Activity DSL with type-safe EntityType/NonEntityDomain contexts.

    Extracts structured activity data from markdown text containing
    Activity Lines with @context(), @when(), @priority(), etc. tags.

    **Type Safety:**

    The parser converts @context() string values to EntityType or NonEntityDomain enum
    values, providing compile-time verification. Invalid context strings result
    in parse errors with clear messages listing valid options.

    **Usage:**

    ```python
    parser = ActivityDSLParser()

    # Parse single line
    result = parser.parse_line("- [ ] Call mom @context(task) @priority(1)")
    if result.is_ok:
        activity = result.value
        print(activity.description)  # "Call mom"
        print(activity.contexts)  # [EntityType.TASK]
        print(activity.priority)  # 1

        # Type-safe context checking
        if EntityType.TASK in activity.contexts:
            print("This is a task!")

    # Parse full journal
    journal_text = '''
    ### Today's Focus

    - [ ] Morning meditation @context(habit) @duration(20m) @energy(spiritual)
    - [ ] Write proposal @context(task) @priority(1) @when(2025-11-27T09:00)
    - [ ] Learn Python async @context(task,learning) @ku(ku.tech.python-async)
    '''

    result = parser.parse_journal(journal_text)
    if result.is_ok:
        parsed = result.value
        for task in parsed.get_tasks():
            print(f"Task: {task.description}")
    ```

    **Error Handling:**

    Invalid context values produce clear error messages:

    ```python
    result = parser.parse_line("- [ ] Test @context(invalid_type)")
    if result.is_error:
        print(result.error.user_message)
        # "Invalid context types: ['invalid_type']. Valid types: task, habit, goal, ..."
    ```

    See Also:
        - EntityType: Enum defining Ku-based context values
        - NonEntityDomain: Enum defining non-Entity context values
        - ParsedActivityLine: The parsed activity representation
        - ParsedJournal: Collection of parsed activities
    """

    # ========================================================================
    # REGEX PATTERNS
    # ========================================================================

    # Tag extraction pattern: @tag(value)
    TAG_PATTERN = re.compile(r"@([a-zA-Z_][a-zA-Z0-9_]*)\(([^)]*)\)")

    # Checkbox patterns
    CHECKBOX_UNCHECKED = re.compile(r"^[-*]\s*\[\s*\]\s*")
    CHECKBOX_CHECKED = re.compile(r"^[-*]\s*\[[xX]\]\s*")
    BULLET_ONLY = re.compile(r"^[-*]\s+")

    # Timestamp formats
    ISO_DATETIME_T = re.compile(r"(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})")
    ISO_DATETIME_SPACE = re.compile(r"(\d{4})-(\d{2})-(\d{2})\s+(\d{2}):(\d{2})")
    ISO_DATE_ONLY = re.compile(r"(\d{4})-(\d{2})-(\d{2})\s*$")

    # Duration format: 90m, 1h, 1h30m
    DURATION_PATTERN = re.compile(r"(?:(\d+)h)?(?:(\d+)m)?")

    # Valid @repeat(weekly:...) day names (spec grammar: Mon-Sun)
    WEEKLY_DAYS = frozenset({"Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"})

    def __init__(self) -> None:
        """Initialize the parser."""
        self.logger = get_logger("skuel.dsl.parser")

    # ========================================================================
    # MAIN PARSING METHODS
    # ========================================================================

    def parse_line(
        self,
        line: str,
        source_file: str | None = None,
        source_line_num: int | None = None,
        *,
        masked: str | None = None,
    ) -> Result[ParsedActivityLine]:
        """
        Parse a single Activity Line with type-safe context validation.

        An Activity Line MUST contain @context() to be valid. The context
        values are validated against EntityType and NonEntityDomain enums - invalid
        values produce clear error messages.

        Args:
            line: The raw line text
            source_file: Optional source file path for tracking
            source_line_num: Optional line number in source

        Returns:
            Result containing ParsedActivityLine with EntityType/NonEntityDomain contexts, or error

        Example:
            ```python
            result = parser.parse_line("- [ ] Call mom @context(task) @priority(1)")
            if result.is_ok:
                activity = result.value
                assert EntityType.TASK in activity.contexts  # Type-safe!
            ```
        """
        if not line or not line.strip():
            return Result.fail(
                Errors.validation(
                    message="Empty line",
                    field="line",
                    value=line,
                )
            )

        # Check for @context() - required for Activity Line. A marker inside
        # inline code is documentation-by-example, not intent (see
        # has_context_marker) — a legend line like "> Events: `- [ ] Description
        # @context(event) …`" minted a junk Event on 2026-08-27. ``masked`` is
        # the caller's document-level mask when a code span straddles lines
        # (parse_journal); alone, a line is masked for its own spans only.
        masked_line = mask_inline_code(line) if masked is None else masked
        if "@context(" not in masked_line:
            return Result.fail(
                Errors.validation(
                    message="Not an Activity Line (missing @context)",
                    field="line",
                    value=line[:50],
                )
            )

        try:
            # Extract all tags
            tags = self._extract_tags(line, masked_line)

            # Validate @context exists and has values
            if "context" not in tags or not tags["context"]:
                return Result.fail(
                    Errors.validation(
                        message="@context() is empty",
                        field="context",
                        value="",
                    )
                )

            # Parse contexts to EntityType/NonEntityDomain (type-safe)
            contexts_result = self._parse_contexts(tags["context"])
            if contexts_result.is_error:
                return Result.fail(contexts_result)

            contexts = contexts_result.value

            # Extract description (everything before first @tag, minus checkbox)
            description = self._extract_description(line, masked_line)

            # A tags-only line has no human-readable content; extraction would
            # mint a titleless entity, so fail it like any other invalid line.
            if not description:
                return Result.fail(
                    Errors.validation(
                        message="Activity Line has no description — add text before the tags",
                        field="description",
                        value=line[:50],
                    )
                )

            # Check checkbox state
            is_checked = bool(self.CHECKBOX_CHECKED.match(line))

            # The ADR-070 🆔 join key is read on BOTH parse doors: SKUEL's
            # outbound pass injects it into any checkbox line it tracks, DSL
            # lines included, and a token the inbound side could not read
            # back would make the line's identity one-directional (moved, it
            # would lose its task). It is SKUEL's key, not the obsidian-tasks
            # vocabulary — 📅/⏳/priority emoji stay literal here (one
            # vocabulary per line, DSL_USAGE_GUIDE § The Parse Contract).
            vault_id_match = VAULT_ID_RE.search(masked_line)
            vault_id = vault_id_match.group(1) if vault_id_match else None

            # Parse optional tags
            when = self._parse_when(tags.get("when"))
            priority = self._parse_priority(tags.get("priority"))
            duration = self._parse_duration(tags.get("duration"))
            energy = self._parse_list_value(tags.get("energy", ""))
            repeat = self._parse_repeat(tags.get("repeat"))
            primary_ku = self._parse_ku(tags.get("ku"))
            links = self._parse_links(tags.get("link", ""))

            # A written tag whose value didn't parse degrades softly (value
            # dropped, line kept) — record the drop so it can surface in the
            # extraction summary instead of server logs only.
            tag_warnings: list[str] = []
            if tags.get("when") and when is None:
                tag_warnings.append(
                    f"@when({tags['when']}) not parseable — schedule dropped "
                    "(use YYYY-MM-DD or YYYY-MM-DDTHH:MM)"
                )
            if tags.get("priority") and priority is None:
                tag_warnings.append(
                    f"@priority({tags['priority']}) invalid — dropped (use 1-5, 1 = highest)"
                )
            if tags.get("duration") and duration is None:
                tag_warnings.append(
                    f"@duration({tags['duration']}) invalid — dropped (use units, e.g. 90m, 1h30m)"
                )
            if tags.get("repeat") and repeat is None:
                tag_warnings.append(
                    f"@repeat({tags['repeat']}) unknown pattern — dropped "
                    "(daily, weekly:Mon,Wed, monthly:1,15, every:3d)"
                )
            if tags.get("ku") and primary_ku is None:
                tag_warnings.append(
                    f"@ku({tags['ku']}) is not a knowledge unit uid — reference dropped "
                    "(a Ku uid is spelled ku.<namespace>.<slug>)"
                )

            activity = ParsedActivityLine(
                description=description,
                contexts=contexts,
                when=when,
                when_has_clock_time=when is not None
                and self._when_carries_clock_time(tags.get("when")),
                priority=priority,
                duration_minutes=duration,
                energy_states=energy,
                repeat_pattern=repeat,
                primary_ku=primary_ku,
                links=links,
                source_file=source_file,
                source_line=source_line_num,
                raw_line=line,
                verbatim_line=line,
                is_checked=is_checked,
                vault_id=vault_id,
                tag_warnings=tag_warnings,
            )

            self.logger.debug(
                f"Parsed activity: '{description[:30]}...' "
                f"contexts={[c.value for c in contexts]} priority={priority}"
            )

            return Result.ok(activity)

        except (ValueError, KeyError, AttributeError) as e:
            self.logger.warning(f"Parse error for line: {line[:50]}... - {e}")
            return Result.fail(
                Errors.validation(
                    message=f"Parse error: {e}",
                    field="line",
                    value=line[:50],
                )
            )
        except Exception as e:  # safety-net: catch unexpected errors
            self.logger.warning(f"Unexpected parse error for line: {line[:50]}... - {e}")
            return Result.fail(
                Errors.system(
                    message=f"Parse error: {e}",
                    operation="parse_line",
                    exception=e,
                )
            )

    def parse_journal(
        self, text: str, source_file: str | None = None, entry_kind: str | None = None
    ) -> Result[ParsedJournal]:
        """
        Parse a full journal/document for Activity Lines.

        Scans all lines: `@context()` lines parse via the SKUEL DSL; any other
        markdown checkbox line (`- [ ]` / `- [x]`) gets a second pass through the
        obsidian-tasks adapter, so periodic notes authored in Obsidian extract
        Tasks without `@context` tags.

        Args:
            text: Full document text
            source_file: Optional source file path
            entry_kind: Periodic-note kind (daily/weekly/...) stamped as a
                ``period:{kind}`` tag on obsidian-tasks lines (see
                `obsidian_task_line_to_parsed`)

        Returns:
            Result containing ParsedJournal with all activities (type-safe contexts)
        """
        if not text:
            return Result.ok(
                ParsedJournal(
                    activities=[],
                    total_lines=0,
                    activity_lines_found=0,
                    source_file=source_file,
                )
            )

        # Local import avoids a module-load cycle: the adapter constructs
        # ParsedActivityLine, defined above in this module.
        from core.services.dsl.obsidian_tasks_adapter import obsidian_task_line_to_parsed

        lines = text.split("\n")
        # Code spans are literal text, on every line they cover — including a
        # span that straddles lines, which a per-line mask cannot see.
        masked_lines = mask_code_spans_in_lines(lines)
        activities: list[ParsedActivityLine] = []
        errors: list[str] = []

        for line_num, (line, masked) in enumerate(zip(lines, masked_lines, strict=True), start=1):
            # A line lying entirely inside a code span is literal text for BOTH
            # doors — neither a marker line nor a checkbox line.
            if line.strip() and not masked.strip():
                continue
            # Non-@context lines: try the obsidian-tasks checkbox adapter.
            if "@context(" not in masked:
                obsidian = obsidian_task_line_to_parsed(
                    line,
                    entry_kind=entry_kind,
                    source_file=source_file,
                    source_line=line_num,
                )
                if obsidian is not None:
                    activities.append(obsidian)
                continue

            result = self.parse_line(line, source_file, line_num, masked=masked)

            if result.is_ok:
                activities.append(result.value)
            else:
                errors.append(
                    f"Line {line_num}: {result.error.user_message if result.error else 'Unknown error'}"
                )

        parsed = ParsedJournal(
            activities=activities,
            total_lines=len(lines),
            activity_lines_found=len(activities),
            parse_errors=errors,
            source_file=source_file,
        )

        self.logger.debug(
            f"Parsed journal: {len(activities)} activities from {len(lines)} lines "
            f"({len(errors)} errors)"
        )

        return Result.ok(parsed)

    # ========================================================================
    # TAG EXTRACTION
    # ========================================================================

    def _extract_tags(self, line: str, masked: str | None = None) -> dict[str, str]:
        """
        Extract all @tag(value) pairs from a line.

        Returns dict mapping tag name to raw value string. ``masked`` is the
        line with its code spans blanked (same length); computed here when the
        caller has no document-level mask.
        """
        tags = {}
        # Tags inside inline code are literal text, never instructions.
        for match in self.TAG_PATTERN.finditer(
            mask_inline_code(line) if masked is None else masked
        ):
            tag_name = match.group(1).lower()
            tag_value = match.group(2).strip()
            tags[tag_name] = tag_value
        return tags

    def _extract_description(self, line: str, masked: str | None = None) -> str:
        """
        Extract the human-readable description from the line.

        Steps:
        1. Remove leading checkbox/bullet
        2. Remove all @tag() segments
        3. Trim whitespace

        ``masked`` is the line with its code spans blanked (same length).
        """
        # Remove checkbox or bullet
        text = self.CHECKBOX_UNCHECKED.sub("", line)
        text = self.CHECKBOX_CHECKED.sub("", text)
        text = self.BULLET_ONLY.sub("", text)
        # The subs above strip a LEADING prefix only, so the masked copy aligns
        # with ``text`` once the same prefix length is dropped.
        masked_line = mask_inline_code(line) if masked is None else masked
        masked_text = masked_line[len(line) - len(text) :]

        # Remove all @tag() segments — only the ones that ARE tags. A tag-shaped
        # token inside inline code is part of the description (positions come
        # from the masked copy, which is the same length as ``text``).
        for match in reversed(list(self.TAG_PATTERN.finditer(masked_text))):
            text = text[: match.start()] + text[match.end() :]

        # The 🆔 join key is SKUEL's, never description text (ADR-070) —
        # captured as ``vault_id`` by the caller, stripped here.
        text = VAULT_ID_RE.sub(" ", text)

        # Clean up whitespace
        text = " ".join(text.split())

        return text.strip()

    # ========================================================================
    # VALUE PARSERS
    # ========================================================================

    def _parse_contexts(self, value: str) -> Result[list[EntityType | NonEntityDomain]]:
        """
        Parse @context() value to typed EntityType/NonEntityDomain list.

        Converts comma-separated context strings to EntityType or NonEntityDomain
        enum values, then gates them against ``_DSL_CONTEXT_VOCABULARY`` — the
        13 values a note line can legitimately mean. Typos AND system-side enum
        members (e.g. "interaction") both fail with the same validation error
        listing the sanctioned vocabulary.

        Args:
            value: Raw @context() value (e.g., "task", "habit,learning")

        Returns:
            Result containing list of EntityType/NonEntityDomain values, or validation error

        Example:
            ```python
            result = self._parse_contexts("task,learning")
            # Returns Result.ok([EntityType.TASK, NonEntityDomain.LEARNING])

            result = self._parse_contexts("invalid")
            # Returns Result.fail(ValidationError with valid options)
            ```
        """
        contexts: list[EntityType | NonEntityDomain] = []
        invalid: list[str] = []

        for v in value.split(","):
            v = v.strip().lower()
            if not v:
                continue

            resolved = resolve_context_value(v)

            # A value that resolves to an enum member OUTSIDE the DSL
            # vocabulary (e.g. "interaction", "form_template") is just as
            # invalid as a typo — accepting it would parse a line that can
            # never create anything.
            if resolved is None or resolved not in _DSL_CONTEXT_VOCABULARY:
                invalid.append(v)
                continue

            contexts.append(resolved)

        if invalid:
            valid_options = ", ".join(sorted(e.value for e in _DSL_CONTEXT_VOCABULARY))
            return Result.fail(
                Errors.validation(
                    message=(
                        f"Invalid context types: {invalid}. "
                        f"Valid types: {valid_options}. "
                        "Full reference: docs/dsl/DSL_SPECIFICATION.md"
                    ),
                    field="context",
                    value=value,
                )
            )

        if not contexts:
            return Result.fail(
                Errors.validation(
                    message="@context() must contain at least one valid entity type",
                    field="context",
                    value=value,
                )
            )

        # `learning` is a modifier — an adjective with no noun creates nothing,
        # which would silently drop the line at extraction (Codex on #594).
        if all(c is NonEntityDomain.LEARNING for c in contexts):
            return Result.fail(
                Errors.validation(
                    message=(
                        "learning is a modifier — combine it with an "
                        "entity-creating type, e.g. @context(task,learning)"
                    ),
                    field="context",
                    value=value,
                )
            )

        return Result.ok(contexts)

    def _parse_list_value(self, value: str) -> list[str]:
        """Parse comma-separated values into list (for non-EntityType fields)."""
        if not value:
            return []
        return [v.strip().lower() for v in value.split(",") if v.strip()]

    def _parse_when(self, value: str | None) -> datetime | None:
        """
        Parse @when() timestamp.

        Accepts:
        - 2025-11-27T09:30 (ISO with T)
        - 2025-11-27 09:30 (ISO with space)
        - 2025-11-27 (date only — midnight; matches obsidian-tasks 📅 granularity)

        The date-only midnight is a representation, not a stated time — ask
        :meth:`_when_carries_clock_time` before reading a time of day out of it.
        """
        if not value:
            return None

        # Impossible calendar dates (e.g. 2026-02-31) must degrade like any
        # other unparseable @when — schedule dropped, line kept — instead of
        # escaping as ValueError and failing the whole line in parse_line().
        try:
            # Try ISO with T
            match = self.ISO_DATETIME_T.match(value)
            if match:
                year, month, day, hour, minute = map(int, match.groups())
                return datetime.combine(date(year, month, day), time(hour, minute))

            # Try ISO with space
            match = self.ISO_DATETIME_SPACE.match(value)
            if match:
                year, month, day, hour, minute = map(int, match.groups())
                return datetime.combine(date(year, month, day), time(hour, minute))

            # Date only — the natural short form. Converters that want a date
            # call .date(); time-of-day consumers get midnight.
            match = self.ISO_DATE_ONLY.match(value)
            if match:
                year, month, day = map(int, match.groups())
                return datetime.combine(date(year, month, day), time.min)
        except ValueError as e:
            self.logger.warning(f"Invalid @when date: {value} - {e}")
            return None

        self.logger.warning(f"Could not parse @when value: {value}")
        return None

    def _when_carries_clock_time(self, value: str | None) -> bool:
        """Whether an ``@when()`` value states a clock time as well as a date.

        Only the two datetime forms do; a bare date parses to midnight, and a
        consumer that treated that as "00:00 was requested" would invent a
        time-of-day the author never wrote.
        """
        if not value:
            return False
        return bool(self.ISO_DATETIME_T.match(value) or self.ISO_DATETIME_SPACE.match(value))

    def _parse_priority(self, value: str | None) -> int | None:
        """Parse @priority() value (1-5)."""
        if not value:
            return None
        try:
            priority = int(value)
            if 1 <= priority <= 5:
                return priority
            self.logger.warning(f"Priority {priority} out of range 1-5, ignoring")
            return None
        except ValueError:
            self.logger.warning(f"Invalid priority value: {value}")
            return None

    def _parse_duration(self, value: str | None) -> int | None:
        """
        Parse @duration() value to minutes.

        Accepts: 90m, 1h, 1h30m, 2h15m
        """
        if not value:
            return None

        total_minutes = 0

        # Extract hours
        hours_match = re.search(r"(\d+)h", value)
        if hours_match:
            total_minutes += int(hours_match.group(1)) * 60

        # Extract minutes
        mins_match = re.search(r"(\d+)m", value)
        if mins_match:
            total_minutes += int(mins_match.group(1))

        return total_minutes if total_minutes > 0 else None

    def _parse_repeat(self, value: str | None) -> dict[str, Any] | None:
        """
        Parse @repeat() pattern.

        Accepts:
        - daily
        - weekly:Mon,Wed,Fri
        - monthly:1,15
        - every:3d
        - custom
        """
        if not value:
            return None

        value = value.strip().lower()

        if value == "daily":
            return {"type": "daily"}

        if value == "custom":
            return {"type": "custom"}

        # Malformed-but-prefixed values (weekly:Funday, monthly:x) must return
        # None like any unknown pattern — a non-None dict here would reach the
        # converters as a real recurrence and dodge the tag_warnings report.
        if value.startswith("weekly:"):
            days_str = value[7:]  # Remove "weekly:"
            days = [d.strip().capitalize() for d in days_str.split(",") if d.strip()]
            if not days or any(d not in self.WEEKLY_DAYS for d in days):
                self.logger.warning(f"Invalid weekly repeat days: {value}")
                return None
            return {"type": "weekly", "days": days}

        if value.startswith("monthly:"):
            days_str = value[8:]  # Remove "monthly:"
            raw_days = [d.strip() for d in days_str.split(",") if d.strip()]
            day_numbers = [int(d) for d in raw_days if d.isdigit() and 1 <= int(d) <= 31]
            if not raw_days or len(day_numbers) != len(raw_days):
                self.logger.warning(f"Invalid monthly repeat days: {value}")
                return None
            return {"type": "monthly", "days": day_numbers}

        if value.startswith("every:"):
            interval_str = value[6:]  # Remove "every:"
            # fullmatch, not prefix match: every:2dfoo must drop (and surface
            # in tag_warnings), not silently become "2d". Long unit forms are
            # accepted explicitly — every:3days is natural spelling, and each
            # long form starts with its short unit letter.
            match = re.fullmatch(r"(\d+)\s*(d|h|w|m|days?|hours?|weeks?|months?)", interval_str)
            if match:
                amount = int(match.group(1))
                unit_map = {"d": "days", "h": "hours", "w": "weeks", "m": "months"}
                unit = unit_map[match.group(2)[0]]
                return {"type": "interval", "interval": amount, "unit": unit}

        self.logger.warning(f"Unknown repeat pattern: {value}")
        return None

    def _parse_ku(self, value: str | None) -> str | None:
        """
        Parse @ku() knowledge unit reference.

        A Ku uid has one spelling, authored ``ku.{ns}.{slug}`` (ADR-013), and
        the full uid is returned. A value spelled as a uid in any other way —
        the retired generated ``ku_…`` or colon ``ku:…`` forms — names no Ku:
        it returns None (the line's tag_warnings report it), never rewritten,
        never double-prefixed. The lenient missing-prefix fallback emits the
        authored dot form: machine channels speak canonical spellings
        (emission rule).
        """
        if not value:
            return None

        # Clean up the value
        value = value.strip()

        if value.startswith("ku."):
            return value

        if value.startswith(("ku_", "ku:")):
            # Prefixing either would mint garbage (``ku.ku_…``) that silently
            # misses every Ku; omit the reference and say why.
            self.logger.warning(f"Rejected KU reference not spelled ku.{{ns}}.{{slug}}: {value}")
            return None

        self.logger.warning(f"Invalid KU format (missing ku prefix): {value}")
        # Be lenient - add prefix if missing
        return f"ku.{value}"

    def _parse_links(self, value: str) -> list[dict[str, str]]:
        """
        Parse @link() connections: ``type:uid[, type:uid...]``.

        The id after the prefix IS the entity's stored uid — authored
        ``goal.{grouping}.{slug}`` / ``ku.{ns}.{slug}`` or generated
        ``goal_{random}`` (a Ku is authored only) — and it is stored bare. The prefix only names
        the label a sink checks (``EntityType.from_string`` resolves aliases
        such as ``lp``); it is never prepended and nothing resolves a title
        or a path to a uid. Every sink admits the id against the graph (the
        entry's APPLIES_KNOWLEDGE write takes a published Ku or PathStep, the
        create doors run the link guard), so only a stored uid ever lands.

        Returns list of dicts: [{"type": "goal", "id": "goal_5d7e1a9c3b2f8064"}, ...]
        """
        if not value:
            return []

        links = []
        for link_str in value.split(","):
            link_str = link_str.strip()
            if ":" not in link_str:
                continue
            # The type is the text before the first colon; the id is the rest.
            raw_type, raw_id = link_str.split(":", 1)
            link_type = raw_type.strip().lower()
            link_id = raw_id.strip()
            if not link_type or not link_id:
                continue
            normalized = EntityType.from_string(link_type)
            if normalized is not None:
                link_type = normalized.value
            links.append({"type": link_type, "id": link_id})

        return links


# ============================================================================
# CONVENIENCE FUNCTIONS
# ============================================================================


def parse_activity_line(line: str) -> Result[ParsedActivityLine]:
    """
    Convenience function to parse a single Activity Line.

    Args:
        line: Raw line text containing @context() and other tags

    Returns:
        Result containing ParsedActivityLine with type-safe EntityType/NonEntityDomain contexts

    Example:
        ```python
        result = parse_activity_line("- [ ] Call mom @context(task)")
        if result.is_ok:
            assert EntityType.TASK in result.value.contexts
        ```
    """
    parser = ActivityDSLParser()
    return parser.parse_line(line)


def parse_journal_text(text: str) -> Result[ParsedJournal]:
    """
    Convenience function to parse journal text.

    Args:
        text: Full journal text

    Returns:
        Result containing ParsedJournal with all activities (type-safe EntityType/NonEntityDomain contexts)
    """
    parser = ActivityDSLParser()
    return parser.parse_journal(text)


_BACKTICK_RUN = re.compile(r"`+")


def _escaped_at(line: str, index: int) -> bool:
    """Whether the character at ``index`` sits behind an odd run of backslashes."""
    backslashes = 0
    while index - backslashes - 1 >= 0 and line[index - backslashes - 1] == "\\":
        backslashes += 1
    return backslashes % 2 == 1


def parsed_vault_ids(text: str) -> set[str]:
    """The 🆔s on the lines ``parse_journal`` reads as activity lines — both doors.

    The move / revival branch of extraction asks which 🆔s a note holds *on
    activity lines*: a 🆔 mentioned in prose ("see 🆔 sk_…") or sitting inside
    a code span is not a line the outbound pass could ever write to, and
    provenance re-pointed onto it would be stranded on the wrong note. One
    parse path, so the oracle can never disagree with what extraction will
    then recognise. (The deleted-line verdict deliberately uses the wider raw
    token scan — there, a 🆔 anywhere in the text is a reason NOT to retire.)
    """
    parsed = ActivityDSLParser().parse_journal(text)
    if parsed.is_error:
        return set()
    return {activity.vault_id for activity in parsed.value.activities if activity.vault_id}


def named_knowledge_uids(text: str) -> list[str]:
    """Every knowledge uid the text names with ``@ku`` or ``@link(ku:…|ps:…)``, on any line.

    Read the way an activity line reads its tags (code spans are literal text),
    but on every line, valid or not: a line that fails to parse — an unknown
    ``@context``, a missing description — still names what its tags name. So
    this is never smaller than the references extraction links, and is what a
    link the owner named is kept by: only deleting the reference from the text
    unnames it. Deduplicated, in text order.
    """
    parser = ActivityDSLParser()
    lines = text.split("\n")
    named: dict[str, None] = {}
    for line, masked in zip(lines, mask_code_spans_in_lines(lines), strict=True):
        if "@" not in masked:
            continue
        tags = parser._extract_tags(line, masked)
        ku_uid = parser._parse_ku(tags.get("ku"))
        if ku_uid:
            named[ku_uid] = None
        for link in parser._parse_links(tags.get("link", "")):
            if link["type"] in (EntityType.PATH_STEP.value, EntityType.KU.value):
                named[link["id"]] = None
    return list(named)


def mask_code_spans_in_lines(lines: list[str]) -> list[str]:
    """Blank every CommonMark code span, pairing backtick runs in DOCUMENT order.

    A code span opens with a backtick run and closes at the NEXT run of the
    same length — anywhere later in the document, including a later line
    (CommonMark lets a span contain line endings). Runs of other lengths in
    between are literal, and an opener with no closer before the paragraph's
    end (the next blank line) is literal text.
    Pairing in document order is what keeps ``Intro `code\\ncontinued` Do it
    @context(task) and `literal` `` right: the line-1 opener closes at the
    FIRST backtick of line 2, so the marker after it is real (Codex #1167 r3 —
    masking each line's own spans first paired that backtick with the wrong
    partner and blanked the marker). Backslash escapes cut both ways (r4): a
    backslash-escaped backtick OUTSIDE a span is a literal character and opens
    nothing (the rest of its run still can), while INSIDE a span escapes do
    not work, so a closer may sit behind a backslash. Every output line keeps
    its length, so a match found on a masked line can be cut out of, or read
    from, the original.
    """
    chars = [list(line) for line in lines]
    runs = [
        (i, m.start(), m.end())
        for i, line in enumerate(lines)
        for m in _BACKTICK_RUN.finditer(line)
    ]
    # A code span is an INLINE element: it cannot cross a blank line, which ends
    # the paragraph (Codex #1167 r5). ``block_end[i]`` is the first blank line
    # at or after line ``i`` — a closer must sit before it.
    block_end: list[int] = [len(lines)] * len(lines)
    next_blank = len(lines)
    for i in range(len(lines) - 1, -1, -1):
        if not lines[i].strip():
            next_blank = i
        block_end[i] = next_blank
    k = 0
    while k < len(runs):
        i, s, e = runs[k]
        if _escaped_at(lines[i], s):
            s += 1  # the escaped backtick is literal; the remainder may open
            if s == e:
                k += 1
                continue
        closer = next(
            (
                idx
                for idx in range(k + 1, len(runs))
                if runs[idx][0] < block_end[i] and runs[idx][2] - runs[idx][1] == e - s
            ),
            None,
        )
        if closer is None:
            k += 1  # literal backticks
            continue
        ci, _cs, ce = runs[closer]
        if i == ci:
            chars[i][s:ce] = [" "] * (ce - s)
        else:
            chars[i][s:] = [" "] * (len(chars[i]) - s)
            for mid in range(i + 1, ci):
                chars[mid] = [" "] * len(chars[mid])
            chars[ci][:ce] = [" "] * ce
        k = closer + 1
    return ["".join(line) for line in chars]


def mask_inline_code(line: str) -> str:
    """The line with every inline-code span replaced by spaces of the same length.

    Markdown inline code (``` `…` ```) is literal text — a legend showing the
    syntax, a note about the tag itself — never an instruction. One line on
    its own: the same document-order pairing as ``mask_code_spans_in_lines``,
    so the two never disagree.
    """
    return mask_code_spans_in_lines([line])[0]


def has_context_marker(line: str) -> bool:
    """Whether the line carries a real ``@context(`` marker (outside inline code)."""
    return "@context(" in mask_inline_code(line)


def is_activity_line(line: str) -> bool:
    """
    Quick check if a line is an Activity Line.

    Activity Lines contain @context().
    """
    return has_context_marker(line)
