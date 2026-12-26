---
updated: 2026-12-26
---

# FormGenerator User Guide

**Location:** `ui/patterns/form_generator.py`
**Import:** `from ui.patterns.form_generator import FormGenerator`

FormGenerator creates MonsterUI-styled forms automatically from Pydantic request models. Point it at a model, and it introspects fields, types, constraints, and enums to produce a complete, styled form.

---

## Quick Start

```python
from core.models.task.task_request import TaskCreateRequest
from ui.patterns.form_generator import FormGenerator

# Minimal usage — all fields from the model
form = FormGenerator.from_model(TaskCreateRequest, action="/api/tasks")
```

This generates a `<form>` with:
- One input per model field (type-appropriate: text, number, select, etc.)
- MonsterUI styling (`uk-input`, `uk-select`, etc.)
- Labels from `Field(description=...)` or auto-generated from field names
- Pydantic constraint attributes (`min`, `max`, `minlength`, `maxlength`)
- Alpine.js `formValidator` for client-side validation
- A submit button

---

## API Reference

### `FormGenerator.from_model()`

The primary method. All parameters except `model_class` are optional.

```python
FormGenerator.from_model(
    model_class,          # Required: Pydantic BaseModel class
    action="/api/tasks",  # Form action URL
    method="POST",        # HTTP method
    submit_label="Submit",# Submit button text
    include_fields=None,  # Only these fields (list[str])
    exclude_fields=None,  # Skip these fields (list[str])
    field_order=None,     # Custom ordering (list[str])
    sections=None,        # Grouped fields (dict[str, list[str]])
    custom_widgets=None,  # Override widgets (dict[str, FT])
    help_texts=None,      # Per-field help (dict[str, str])
    hidden_fields=None,   # Hidden inputs (dict[str, str])
    form_attrs=None,      # Extra form attributes (dict[str, Any])
    values=None,          # Pre-fill values (dict[str, Any])
    as_fragment=False,    # True = Div with fields only, no <form>
)
```

### `FormGenerator.from_instance()`

Convenience for edit forms. Extracts values from a dataclass or dict.

```python
FormGenerator.from_instance(
    TaskUpdateRequest,
    existing_task,           # Frozen dataclass or dict
    action=f"/tasks/edit-save?uid={task.uid}",
    submit_label="Save Changes",
    include_fields=["title", "description", "priority"],
)
```

---

## Field Selection

### include_fields / exclude_fields

```python
# Only show these 3 fields
FormGenerator.from_model(
    TaskCreateRequest,
    action="/api/tasks",
    include_fields=["title", "description", "priority"],
)

# Show all fields except internal ones
FormGenerator.from_model(
    TaskCreateRequest,
    action="/api/tasks",
    exclude_fields=["created_at", "updated_at", "uid"],
)
```

### field_order

Reorder fields without filtering:

```python
FormGenerator.from_model(
    TaskCreateRequest,
    action="/api/tasks",
    include_fields=["title", "priority", "due_date", "description"],
    field_order=["title", "priority", "due_date", "description"],
)
```

---

## Sections

Group fields into labeled sections with visual dividers. When `sections` is provided, `include_fields` and `field_order` are ignored.

```python
FormGenerator.from_model(
    GoalCreateRequest,
    action="/api/goals",
    sections={
        "Basic Information": ["title", "description", "why_important"],
        "Classification": ["goal_type", "domain", "timeframe", "priority"],
        "Timeline": ["start_date", "target_date"],
    },
)
```

Each section renders as:
- An H3 heading with the section title
- The fields in order
- A bottom border divider (except the last section)

`exclude_fields` still applies within sections. Fields listed in sections that don't exist on the model are silently skipped.

### Consistency across Activity Domains

All 6 Activity Domains (Tasks, Goals, Habits, Events, Choices, Principles) should use the same section pattern for their create forms:

```python
sections={
    "Basic Information": ["title", "description", ...domain-specific...],
    "Classification": ["priority", "domain", ...domain-specific...],
    "Timeline": ["start_date", "target_date", ...],
}
```

---

## Help Text

Add per-field help text that appears below the input:

```python
FormGenerator.from_model(
    GoalCreateRequest,
    action="/api/goals",
    include_fields=["title", "why_important"],
    help_texts={
        "title": "A clear, actionable goal title",
        "why_important": "What makes this goal meaningful to you?",
    },
)
```

Help text renders as a `<p>` with `text-sm text-muted-foreground` styling, between the input and the error display.

---

## Pre-filling (Edit Forms)

### Via values dict

```python
FormGenerator.from_model(
    TaskUpdateRequest,
    action="/tasks/edit-save?uid=task_123",
    values={"title": "Fix bug", "priority": Priority.HIGH},
)
```

### Via from_instance

```python
task = await service.get("task_123")
FormGenerator.from_instance(
    TaskUpdateRequest,
    task,  # Frozen dataclass — fields matched by name
    action=f"/tasks/edit-save?uid={task.uid}",
    submit_label="Save Changes",
)
```

Value handling by type:
- **Text/Number:** sets `value="..."` attribute
- **Textarea:** sets content between tags
- **Select (enum):** sets `selected` on matching option
- **Checkbox:** sets `checked` attribute (see the boolean row below — a checkbox is two elements)
- **Date:** calls `.isoformat()` on date/datetime objects

---

## Hidden Fields

Add hidden inputs for entity UIDs, versions, or other non-visible data:

```python
FormGenerator.from_model(
    TaskUpdateRequest,
    action="/tasks/edit-save",
    include_fields=["title", "description"],
    hidden_fields={"uid": "task_abc123", "version": "3"},
)
```

---

## Custom Widgets

Override the auto-generated widget for any field. Custom widgets are still wrapped with the field's label and error display:

```python
from ui.forms import Textarea, Input

FormGenerator.from_model(
    TaskCreateRequest,
    action="/api/tasks",
    include_fields=["title", "description"],
    custom_widgets={
        "description": Textarea(
            name="description",
            rows=8,
            placeholder="Detailed description...",
        ),
    },
)
```

---

## HTMX Integration

Use `form_attrs` to add HTMX attributes:

```python
FormGenerator.from_model(
    TaskCreateRequest,
    action="/api/tasks",
    form_attrs={
        "hx_post": "/api/tasks",
        "hx_target": "#task-list",
        "hx_swap": "beforeend",
    },
)
```

---

## Alpine.js

By default, every form gets `x-data="formValidator"` and `@submit="validate($event)"`. Override or disable via `form_attrs`:

```python
# Use a different Alpine component (must be registered in a /static/js/ bundle).
# Clear @submit too: the default is "validate($event)", and a component that
# does not implement validate() throws "validate is not defined" on submit.
# revisionForm exposes added / addPoint() (and reads its fpRows / fpRowTemplate
# refs), not validate.
FormGenerator.from_model(
    ...,
    form_attrs={"x-data": "revisionForm", "@submit": None},
)

# Disable Alpine entirely
FormGenerator.from_model(
    ...,
    form_attrs={"x-data": None, "@submit": None},
)
```

---

## Fragment Mode: Embedding Forms in PathSteps

`as_fragment=True` returns a `<div>` with fields only — no `<form>` tag, no submit button. Use this to embed interactive form fields within PathStep content.

### Use case: Interactive exercise within a PathStep

```python
from fasthtml.common import Div, Form, H2, P
from ui.components import Button, ButtonT

# PathStep content with embedded exercise form
def render_path_step_with_exercise(path_step, exercise):
    exercise_fields = FormGenerator.from_model(
        UserEntryRequest,
        include_fields=["response", "confidence_level"],
        values={"confidence_level": 0.5},
        help_texts={
            "response": "Write your answer to the exercise above",
            "confidence_level": "How confident are you? (0.0 = guessing, 1.0 = certain)",
        },
        as_fragment=True,
    )

    return Div(
        # PathStep content
        H2(path_step.title),
        Div(path_step.rendered_content, cls="prose"),

        # Embedded exercise form
        Form(
            H2("Exercise", cls="text-lg font-semibold"),
            P(exercise.instructions, cls="mb-4"),
            exercise_fields,  # Fragment slots in here
            Button("Submit Answer", type="submit", cls=ButtonT.primary),
            action=f"/api/submissions?exercise_uid={exercise.uid}",
            method="POST",
            hx_post=f"/api/submissions?exercise_uid={exercise.uid}",
            hx_target="#feedback-area",
        ),

        # Feedback area (populated by HTMX after submission)
        Div(id="feedback-area"),
    )
```

### Composing multiple fragments

```python
# Combine fields from different models into one form
basic_fields = FormGenerator.from_model(
    BasicInfoRequest,
    include_fields=["title", "description"],
    as_fragment=True,
)
settings_fields = FormGenerator.from_model(
    SettingsRequest,
    include_fields=["priority", "visibility"],
    as_fragment=True,
)

form = Form(
    basic_fields,
    settings_fields,
    Button("Create", type="submit", cls=ButtonT.primary),
    action="/api/create",
    method="POST",
)
```

---

## Type Mapping Reference

| Python Type | Widget | MonsterUI Class |
|-------------|--------|-----------------|
| `str` | `<input type="text">` | `uk-input` |
| `str` (name contains "description", "notes", "content", "body") | `<textarea>` | `uk-textarea` |
| `int`, `float` | `<input type="number">` | `uk-input` |
| `bool` | hidden `"false"` companion + `<input type="checkbox" value="true">` | `uk-checkbox` |
| `date` | `<input type="date">` | `uk-input` |
| `datetime` | `<input type="datetime-local">` | `uk-input` |
| `Enum` subclass | `<select>` | `uk-select` |
| `list[str]` | `<textarea>` | `uk-textarea` |

**Why a boolean is two elements:** an unchecked checkbox is not a successful control — the
browser omits it from the POST entirely. Downstream that reads as "field absent", which
`parse_form_body` leaves out of `model_fields_set` and an `*UpdateIntent` therefore leaves
`UNSET`, so a box could be turned on but never off from an edit form. The hidden companion
renders first and carries `"false"`; a checked box appends `"true"` after it, and
Starlette's `FormData` resolves a repeated key to its **last** value, so checked wins.
Pinned by `tests/unit/adapters/test_edit_form_edge_clear.py`.

### Pydantic metadata overrides

```python
# Force a specific widget type
title: str = Field(..., json_schema_extra={"ui_widget": "textarea"})

# Custom label (overrides description)
title: str = Field(..., metadata=[{"ui_label": "Goal Title"}])

# Custom placeholder
title: str = Field(..., metadata=[{"ui_placeholder": "e.g., Learn Spanish"}])
```

---

## Complete Example: Activity Domain Create Form

Each Activity Domain declares its create and edit forms in `ui/activities/{domain}_form.py`
through `render_activity_form` (`ui/patterns/activity_form_helper.py`), which supplies the
action URL, submit label and form id every domain shares, and the attributes htmx sends the
form by: `hx-post` to the form's own `action`, `hx-target` the form's block
(`#activity-form`, `render_activity_form_block`), `hx-swap="outerHTML show:window:top"`,
`hx-disabled-elt` on the submit button, and `hx-disinherit="*"`, so a picker inside the
form inherits none of them. `method` and `action` stay for a browser with scripting off.
A form takes a `FormFill`: the values a refused submit posted and each picker's selection.

```python
# ui/activities/tasks_form.py
def TaskCreateForm(fill: FormFill = NO_FILL) -> Any:
    return render_activity_form(
        domain_slug="tasks",
        entity_name="Task",
        request_model=TaskCreateRequest,
        operation="create",
        sections=_CREATE_SECTIONS,   # {"Basics": {"icon": ..., "accent": ..., "fields": [...]}, ...}
        labels=_FIELD_LABELS,
        help_texts=_FIELD_HELP,
        custom_widgets={
            "parent_uid": fill.picker("parent_uid", "task"),
            "contributes_to_goal_uids": fill.picker("contributes_to_goal_uids", "goal"),
            "reinforces_habit_uid": fill.picker("reinforces_habit_uid", "habit"),
        },
        values=fill.values,
    )
```

The pages that serve it — `GET|POST /tasks/create`, `GET|POST /tasks/edit` — are generated for
all six domains by `create_activity_form_routes` (`adapters/inbound/activity_ui_factory.py`)
from the domain's `ActivityFormConfig`. The page holds the form in its block; htmx sends it.
A submit that writes is redirected to the detail page (`Redirect(...)`, FastHTML's: the
`HX-Redirect` header to htmx). A submit the request model rejects or the service refuses
answers the block again, the refusal's banner over the form built with
`FormFill(values=await posted_form_values(request, Model), picked=...)`, at the refusal's
status (`refuse_unavailable`), and htmx swaps it in where the block was. The learner finds
what they typed: a text field its text, a checkbox its state, a picker its selection under the
title read as the requesting user. On an edit the posted values show in place of the stored ones.

No answer to the POST is a page. A browser keeps the answer to a form POST in the tab's
history and can show it, or send the POST again, under whoever signs in next. A POST that
htmx did not send (scripting off) is answered with a 303 and no body: the detail page when
it wrote, the form's own address when it was refused, where the form starts again without
what was typed. See [API_VALIDATION_PATTERNS.md](API_VALIDATION_PATTERNS.md) § When to Use
Each Pattern.
