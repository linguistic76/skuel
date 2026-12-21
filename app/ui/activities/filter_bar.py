"""Config-driven filter bar for Activity Domain list views.

Eliminates 6 near-identical XyzFilterBar() functions with a single
data-driven component. Each domain provides filter/sort configs;
the component handles rendering and HTMX wiring.

Usage:
    from ui.activities.filter_bar import ActivityFilterBar, FilterBarConfig, FilterSelect

    TASKS_FILTER_CONFIG = FilterBarConfig(
        fragment_url="/tasks/list-fragment",
        list_target_id="task-list",
        filters=[
            FilterSelect(
                name="status", label="Status",
                options=[("Active", "active"), ("Completed", "completed"), ("All", "all")],
                default="active",
            ),
        ],
        sort_options=[("Priority", "priority"), ("Title", "title")],
        sort_default="priority",
    )

    ActivityFilterBar(TASKS_FILTER_CONFIG, current_values={"status": "active", "sort_by": "priority"})
"""

from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

from fasthtml.common import Div, Form, Option

from core.models.enums.entity_enums import EntityType
from core.utils.activity_list_views import (
    CHOICE_LIST_VIEW,
    EVENT_LIST_VIEW,
    GOAL_LIST_VIEW,
    HABIT_LIST_VIEW,
    PRINCIPLE_LIST_VIEW,
    TASK_LIST_VIEW,
)
from ui.forms import Label, Select

if TYPE_CHECKING:
    from fasthtml.common import FT


@dataclass(frozen=True)
class FilterSelect:
    """Configuration for a single filter dropdown.

    Attributes:
        name: Query parameter name (e.g. "status", "priority", "category").
        label: Display label for the dropdown.
        options: List of (display_text, value) tuples.
        default: Default selected value.
    """

    name: str
    label: str
    options: list[tuple[str, str]]
    default: str = "all"


@dataclass(frozen=True)
class FilterBarConfig:
    """Full configuration for a domain's filter bar.

    Attributes:
        fragment_url: HTMX GET url for list fragment (e.g. "/tasks/list-fragment").
        list_target_id: HTML id of the list container (e.g. "task-list").
        filters: Ordered list of filter dropdowns to render.
        sort_options: List of (display_text, value) tuples for the Sort dropdown.
        sort_default: Default sort value.
        columns: Responsive grid columns for sm+ breakpoint. Defaults to
            total number of dropdowns (filters + sort).
    """

    fragment_url: str
    list_target_id: str
    filters: list[FilterSelect] = field(default_factory=list)
    sort_options: list[tuple[str, str]] = field(default_factory=list)
    sort_default: str = "title"
    columns: int | None = None


def with_user_categories(
    config: FilterBarConfig,
    categories: list[str] | None,
    *,
    some_have_none: bool = False,
) -> FilterBarConfig:
    """Rebuild the "category" dropdown from the user's live category values.

    Sourced from ``service.search.list_user_categories(user_uid)`` — distinct
    category values actually present on the user's entities, instead of a
    hardcoded enum list full of options that match nothing.

    Behavior:
        - ``categories is None`` (fetch failed): return ``config`` unchanged —
          conservative static fallback.
        - A filter that cannot narrow anything is noise: with no category, or
          with one that every entity holds, the dropdown is dropped.
        - Otherwise (two or more categories, or one beside entities that hold
          none) the existing "category" dropdown is replaced in place (or one
          is inserted before Sort if the domain had none) with "All" + the
          live values.

    Args:
        config: The domain's static FilterBarConfig.
        categories: Live category values for this user, or None on fetch failure.
        some_have_none: Whether any of the user's entities holds no category, so
            that a single category still narrows the list.

    Returns:
        A FilterBarConfig copy with the category dropdown rebuilt.
    """
    if categories is None:
        return config

    others = [f for f in config.filters if f.name != "category"]
    narrows = len(categories) >= 2 or (len(categories) == 1 and some_have_none)
    if not narrows:
        return replace(config, filters=others, columns=None)

    options = [("All", "all")] + [
        (value.replace("_", " ").title(), value) for value in sorted(categories)
    ]
    category_select = FilterSelect(name="category", label="Category", options=options)

    new_filters = list(config.filters)
    existing_idx = next((i for i, f in enumerate(new_filters) if f.name == "category"), None)
    if existing_idx is None:
        new_filters.append(category_select)
    else:
        new_filters[existing_idx] = category_select

    return replace(config, filters=new_filters, columns=None)


def ActivityFilterBar(
    config: FilterBarConfig,
    current_values: dict[str, str] | None = None,
) -> FT:
    """Render a config-driven filter bar for any Activity Domain.

    Args:
        config: Domain filter bar configuration.
        current_values: Current filter values from query params. Keys are
            filter names + "sort_by". Missing keys use defaults from config.
    """
    values = current_values or {}

    selects: list[FT] = []

    for f in config.filters:
        selected = values.get(f.name, f.default)
        selects.append(
            Div(
                Label(f.label, cls="block text-sm font-medium text-muted-foreground mb-1"),
                Select(
                    *[Option(text, value=val, selected=selected == val) for text, val in f.options],
                    name=f.name,
                ),
            )
        )

    if config.sort_options:
        sort_selected = values.get("sort_by", config.sort_default)
        selects.append(
            Div(
                Label("Sort", cls="block text-sm font-medium text-muted-foreground mb-1"),
                Select(
                    *[
                        Option(text, value=val, selected=sort_selected == val)
                        for text, val in config.sort_options
                    ],
                    name="sort_by",
                ),
            )
        )

    sm_cols = config.columns if config.columns is not None else len(selects)

    return Form(
        Div(
            *selects,
            cls=f"grid grid-cols-1 sm:grid-cols-{sm_cols} gap-2",
        ),
        hx_get=config.fragment_url,
        hx_target=f"#{config.list_target_id}",
        hx_trigger="change",
        hx_include="[name]",
        cls="mb-4",
    )


# All 6 Activity Domain filter bar configurations, by the domain's EntityType —
# the Activity UI factory renders its domain's entry. Each ``fragment_url`` is the
# domain's ``/{plural_slug}/list-fragment`` route and each ``list_target_id`` its
# ``{value}-list`` id, the names that factory derives from the same EntityType.
FILTER_CONFIGS: dict[EntityType, FilterBarConfig] = {
    EntityType.TASK: FilterBarConfig(
        fragment_url="/tasks/list-fragment",
        list_target_id="task-list",
        filters=[
            FilterSelect(
                name="status",
                label="Status",
                options=[
                    ("Active", "active"),
                    ("Completed", "completed"),
                    ("Closed", "closed"),
                    ("Overdue", "overdue"),
                    ("All", "all"),
                ],
                default=TASK_LIST_VIEW.default_group,
            ),
            FilterSelect(
                name="priority",
                label="Priority",
                options=[
                    ("All", "all"),
                    ("High", "high"),
                    ("Medium", "medium"),
                    ("Low", "low"),
                ],
                default="all",
            ),
        ],
        sort_options=[
            ("Priority", "priority"),
            ("Due Date", "due_date"),
            ("Recently Updated", "updated"),
            ("Title", "title"),
        ],
        sort_default=TASK_LIST_VIEW.default_sort,
    ),
    EntityType.GOAL: FilterBarConfig(
        fragment_url="/goals/list-fragment",
        list_target_id="goal-list",
        filters=[
            FilterSelect(
                name="status",
                label="Status",
                options=[
                    ("Active", "active"),
                    ("On Track", "on_track"),
                    ("Wobbly", "wobbly"),
                    ("Completed", "completed"),
                    ("Closed", "closed"),
                    ("All", "all"),
                ],
                default=GOAL_LIST_VIEW.default_group,
            ),
        ],
        sort_options=[
            ("Target Date", "target_date"),
            ("Priority", "priority"),
            ("Progress", "progress"),
            ("Title", "title"),
        ],
        sort_default=GOAL_LIST_VIEW.default_sort,
    ),
    EntityType.HABIT: FilterBarConfig(
        fragment_url="/habits/list-fragment",
        list_target_id="habit-list",
        filters=[
            FilterSelect(
                name="status",
                label="Status",
                options=[
                    ("Active", "active"),
                    ("Paused", "paused"),
                    ("Completed", "completed"),
                    ("Closed", "closed"),
                    ("Keystone", "keystone"),
                    ("All", "all"),
                ],
                default=HABIT_LIST_VIEW.default_group,
            ),
            FilterSelect(
                name="category",
                label="Category",
                options=[
                    ("All", "all"),
                    ("Health", "health"),
                    ("Fitness", "fitness"),
                    ("Mindfulness", "mindfulness"),
                    ("Learning", "learning"),
                    ("Productivity", "productivity"),
                    ("Creative", "creative"),
                    ("Social", "social"),
                    ("Financial", "financial"),
                ],
                default="all",
            ),
        ],
        sort_options=[
            ("Streak", "streak"),
            ("Name", "name"),
            ("Recently Created", "created"),
        ],
        sort_default=HABIT_LIST_VIEW.default_sort,
    ),
    EntityType.EVENT: FilterBarConfig(
        fragment_url="/events/list-fragment",
        list_target_id="event-list",
        filters=[
            FilterSelect(
                name="status",
                label="Status",
                options=[
                    ("Upcoming", "upcoming"),
                    ("Today", "today"),
                    ("Active", "active"),
                    ("Completed", "completed"),
                    ("Closed", "closed"),
                    ("All", "all"),
                ],
                default=EVENT_LIST_VIEW.default_group,
            ),
        ],
        sort_options=[
            ("Date", "date"),
            ("Title", "title"),
            ("Recently Created", "created"),
        ],
        sort_default=EVENT_LIST_VIEW.default_sort,
    ),
    EntityType.CHOICE: FilterBarConfig(
        fragment_url="/choices/list-fragment",
        list_target_id="choice-list",
        filters=[
            FilterSelect(
                name="status",
                label="Status",
                options=[
                    ("Pending", "pending"),
                    ("Decided", "decided"),
                    ("Closed", "closed"),
                    ("All", "all"),
                ],
                default=CHOICE_LIST_VIEW.default_group,
            ),
        ],
        sort_options=[
            ("Deadline", "deadline"),
            ("Priority", "priority"),
            ("Recently Created", "created"),
            ("Title", "title"),
        ],
        sort_default=CHOICE_LIST_VIEW.default_sort,
    ),
    EntityType.PRINCIPLE: FilterBarConfig(
        fragment_url="/principles/list-fragment",
        list_target_id="principle-list",
        filters=[
            FilterSelect(
                name="status",
                label="Status",
                options=[("Active", "active"), ("Closed", "closed"), ("All", "all")],
                default=PRINCIPLE_LIST_VIEW.default_group,
            ),
            FilterSelect(
                name="category",
                label="Category",
                options=[
                    ("All", "all"),
                    ("Spiritual", "spiritual"),
                    ("Ethical", "ethical"),
                    ("Relational", "relational"),
                    ("Personal", "personal"),
                    ("Professional", "professional"),
                    ("Intellectual", "intellectual"),
                    ("Health", "health"),
                    ("Creative", "creative"),
                ],
                default="all",
            ),
            FilterSelect(
                name="strength",
                label="Strength",
                options=[
                    ("All", "all"),
                    ("Core", "core"),
                    ("Strong", "strong"),
                    ("Moderate", "moderate"),
                    ("Developing", "developing"),
                    ("Exploring", "exploring"),
                ],
                default="all",
            ),
        ],
        sort_options=[
            ("Strength", "strength"),
            ("Name", "name"),
            ("Recently Created", "created"),
        ],
        sort_default=PRINCIPLE_LIST_VIEW.default_sort,
        columns=4,
    ),
}
