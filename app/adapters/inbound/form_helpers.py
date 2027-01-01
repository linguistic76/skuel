"""
Form data extraction helpers for type-safe FastHTML form handling.

FastHTML form data can return str | UploadFile | None for any field.
These helpers provide type-safe extraction with proper type guards.

Also provides the request-body readers (``parse_body``, ``parse_json_body``,
``parse_form_body``) that validate a body into a Pydantic model as a ``Result``.
"""

import json
import types
from collections.abc import Mapping
from typing import Any, Union, get_args, get_origin

from pydantic import BaseModel, TypeAdapter, ValidationError
from pydantic_core import ErrorDetails
from starlette.datastructures import UploadFile

from adapters.inbound.fasthtml_types import Request
from core.utils.result_simplified import ErrorContext, Errors, Result


def safe_form_string(value: str | UploadFile | None, default: str = "") -> str:
    """
    Extract string from form data safely.

    Args:
        value: Form field value (may be str, UploadFile, or None)
        default: Default value if extraction fails

    Returns:
        Stripped string value or default

    Example:
        >>> form_data = await request.form()
        >>> username = safe_form_string(form_data.get("username"))
        >>> email = safe_form_string(form_data.get("email"), default="")
    """
    if isinstance(value, str):
        return value.strip()
    return default


def safe_form_bool(value: str | UploadFile | None, default: bool = False) -> bool:
    """
    Extract boolean from form data safely.

    Treats "true", "1", "yes", "on" as True (case-insensitive).

    Args:
        value: Form field value (may be str, UploadFile, or None)
        default: Default value if extraction fails

    Returns:
        Boolean value or default

    Example:
        >>> is_active = safe_form_bool(form_data.get("active"))
    """
    if isinstance(value, str):
        return value.strip().lower() in ("true", "1", "yes", "on")
    return default


# ============================================================================
# Request Body Parsing — JSON and Form Data → Pydantic Model
# ============================================================================


async def parse_json_body[T: BaseModel](
    request: Request,
    schema: type[T],
) -> Result[T]:
    """Parse JSON request body into a Pydantic model, returning Result[T].

    Replaces the repeated try/except ValidationError pattern across API routes.

    Args:
        request: Starlette/FastHTML request
        schema: Pydantic model class to validate against

    Returns:
        Result.ok(model) on success, Result.fail(validation error) on failure

    Example::

        result = await parse_json_body(request, SubmitReportRequest)
        if result.is_error:
            return result
        req = result.value
    """
    headers = getattr(request, "headers", None)
    if headers is not None:
        media_type = headers.get("content-type", "").split(";")[0].strip().lower()
        if media_type in FORM_MEDIA_TYPES:
            return Result.fail(Errors.validation("Invalid JSON body"))
    try:
        body = await read_json_body(request)
    except ValueError, RecursionError:
        return Result.fail(Errors.validation("Invalid JSON body"))

    return _validate_body(schema, body)


async def read_json_body(request: Request) -> Any:  # boundary: any JSON document
    """The request's JSON body, exactly as the client sent it.

    FastHTML merges the query string into the JSON body it parses and caches on
    the request before any handler runs, so ``request.json()`` hands back a query
    parameter in place of a same-named body field. This reads the body's bytes
    instead: the body, and only the body. Every JSON body read in
    ``adapters/inbound`` goes through here.

    Raises:
        ValueError: the body is not JSON (``json.JSONDecodeError``, or a
            ``UnicodeDecodeError`` for bytes that are not text)
    """
    return json.loads(await request.body())


# ============================================================================
# Plain-English Pydantic Validation Error Formatting
# ============================================================================

_SYNTHETIC_LOC_PARTS = frozenset({"body", "__root__"})

_FIELD_ACRONYMS: dict[str, str] = {
    "uid": "UID",
    "uids": "UIDs",
    "url": "URL",
    "urls": "URLs",
    "id": "ID",
    "ids": "IDs",
}

_NONE_AS_REQUIRED_TYPES = frozenset(
    {
        "string_type",
        "int_type",
        "float_type",
        "bool_type",
        "date_type",
        "time_type",
        "datetime_type",
        "list_type",
        "dict_type",
        "enum",
        "literal_error",
        "uuid_type",
        "decimal_type",
        "bytes_type",
        "set_type",
        "frozenset_type",
        "tuple_type",
    }
)

_DATE_TYPES = frozenset(
    {
        "date_parsing",
        "date_from_datetime_parsing",
        "date_from_datetime_inexact",
        "date_type",
    }
)

_TIME_TYPES = frozenset({"time_parsing", "time_type"})

_DATETIME_TYPES = frozenset(
    {
        "datetime_parsing",
        "datetime_from_date_parsing",
        "datetime_type",
        "datetime_object_invalid",
        "timezone_naive",
        "timezone_aware",
    }
)

_INT_TYPES = frozenset({"int_parsing", "int_parsing_size", "int_from_float", "int_type"})

_FLOAT_TYPES = frozenset(
    {"float_parsing", "float_type", "finite_number", "decimal_parsing", "decimal_type"}
)

_BOOL_TYPES = frozenset({"bool_parsing", "bool_type"})

_LIST_TYPES = frozenset({"list_type", "set_type", "frozenset_type", "tuple_type"})

_URL_TYPES = frozenset(
    {"url_parsing", "url_type", "url_scheme", "url_syntax_violation", "url_too_long"}
)

_UUID_TYPES = frozenset({"uuid_parsing", "uuid_type", "uuid_version"})

_MODEL_SHAPE_TYPES = frozenset({"model_type", "model_attributes_type", "dataclass_type"})

_DEFAULT_MAX_VALIDATION_ERRORS = 3


def _humanize_segment(segment: str, *, capitalize_first: bool) -> str:
    """Turn a snake_case field segment into plain English (e.g. ``meeting_url`` → ``Meeting URL``)."""
    words: list[str] = []
    for idx, raw_word in enumerate(segment.split("_")):
        if not raw_word:
            continue
        lower = raw_word.lower()
        if lower in _FIELD_ACRONYMS:
            words.append(_FIELD_ACRONYMS[lower])
        elif capitalize_first and idx == 0:
            words.append(lower.capitalize())
        else:
            words.append(lower)
    return " ".join(words)


def _format_field_label(loc: tuple[int | str, ...]) -> tuple[str, str]:
    """Return ``(human_label, raw_leaf)`` from a Pydantic error ``loc`` tuple.

    Skips synthetic prefixes (``body``, ``__root__``). Model-level errors with an
    empty location return ``("", "")``.
    """
    parts = [p for p in loc if not (isinstance(p, str) and p in _SYNTHETIC_LOC_PARTS)]
    if not parts:
        return "", ""

    rendered: list[str] = []
    raw_leaf = ""
    for idx, part in enumerate(parts):
        if isinstance(part, int):
            rendered.append(f"#{part + 1}")
        else:
            raw_leaf = part
            rendered.append(_humanize_segment(part, capitalize_first=idx == 0))
    return " ".join(rendered), raw_leaf


def _first_error_field(exc: ValidationError) -> str:
    """Extract the first failing field name from a ValidationError, or ``'body'``."""
    for err in exc.errors(include_url=False, include_input=False):
        str_parts = [
            p for p in err.get("loc", ()) if isinstance(p, str) and p not in _SYNTHETIC_LOC_PARTS
        ]
        if str_parts:
            return "_".join(str_parts)
    return "body"


def _strip_validator_prefix(msg: str) -> str:
    """Strip Pydantic's ``'Value error, '`` / ``'Assertion failed, '`` prefixes."""
    for prefix in ("Value error, ", "Assertion failed, "):
        if msg.startswith(prefix):
            return msg[len(prefix) :]
    return msg


def _format_single_error(err: ErrorDetails, *, model_title: str) -> str:
    """Format one Pydantic error dict into concise plain English.

    Reads only ``type``, ``loc``, ``msg``, ``ctx``, and whether ``input`` is ``None``.
    Never interpolates ``err["input"]``, type codes, model class names, or doc URLs;
    custom ``ValueError`` validator messages are forwarded verbatim after stripping
    Pydantic's prefix, so any validator that must not echo user text writes an
    input-independent reason.
    """
    err_type = str(err.get("type", ""))
    loc = tuple(err.get("loc", ()))
    label, raw_leaf = _format_field_label(loc)
    ctx_raw = err.get("ctx")
    ctx: Mapping[str, object] = ctx_raw if isinstance(ctx_raw, Mapping) else {}
    raw_msg = str(err.get("msg", "Invalid value"))
    input_is_none = "input" in err and err["input"] is None

    # Model / root shape errors (e.g. a JSON array posted where an object is expected).
    if err_type in _MODEL_SHAPE_TYPES:
        return f"{label} must be an object" if label else "Request body must be an object"

    # Missing required field or blank form control posted as None.
    if err_type == "missing" or (input_is_none and err_type in _NONE_AS_REQUIRED_TYPES):
        return f"{label} is required" if label else "Required fields are missing"

    # Custom validators (@field_validator / @model_validator raising ValueError / AssertionError).
    if err_type in {"value_error", "assertion_error"}:
        reason = _strip_validator_prefix(raw_msg)
        if not label:
            return reason
        lower_reason = reason.lower()
        if lower_reason.startswith(label.lower()) or (
            raw_leaf and lower_reason.startswith(raw_leaf.lower())
        ):
            return reason
        return f"{label}: {reason}"

    subject = label or "Value"

    if err_type == "string_too_short":
        min_len = ctx.get("min_length")
        if min_len == 1:
            return f"{label} is required" if label else "This field is required"
        if min_len is not None:
            return f"{subject} must be at least {min_len} characters"
        return f"{subject} is too short"

    if err_type == "too_short":
        min_len = ctx.get("min_length")
        if min_len == 1:
            return f"{label} is required" if label else "This field is required"
        if min_len is not None:
            return f"{subject} must have at least {min_len} items"
        return f"{subject} has too few items"

    if err_type == "string_too_long":
        max_len = ctx.get("max_length")
        if max_len is not None:
            return f"{subject} must be at most {max_len} characters"
        return f"{subject} is too long"

    if err_type == "too_long":
        max_len = ctx.get("max_length")
        if max_len is not None:
            return f"{subject} must have at most {max_len} items"
        return f"{subject} has too many items"

    if err_type == "greater_than_equal" and "ge" in ctx:
        return f"{subject} must be at least {ctx['ge']}"
    if err_type == "greater_than" and "gt" in ctx:
        return f"{subject} must be greater than {ctx['gt']}"
    if err_type == "less_than_equal" and "le" in ctx:
        return f"{subject} must be at most {ctx['le']}"
    if err_type == "less_than" and "lt" in ctx:
        return f"{subject} must be less than {ctx['lt']}"
    if err_type == "multiple_of" and "multiple_of" in ctx:
        return f"{subject} must be a multiple of {ctx['multiple_of']}"

    if err_type in {"enum", "literal_error"}:
        expected = ctx.get("expected")
        if expected:
            return f"{subject} must be {expected}"
        return f"{subject} has an invalid value"

    if err_type in _DATE_TYPES:
        return f"{subject} must be a valid date"
    if err_type == "date_past":
        return f"{subject} must be in the past"
    if err_type == "date_future":
        return f"{subject} must be in the future"
    if err_type in _TIME_TYPES:
        return f"{subject} must be a valid time"
    if err_type in _DATETIME_TYPES:
        return f"{subject} must be a valid date and time"
    if err_type == "datetime_past":
        return f"{subject} must be in the past"
    if err_type == "datetime_future":
        return f"{subject} must be in the future"
    if err_type in _INT_TYPES:
        return f"{subject} must be a whole number"
    if err_type in _FLOAT_TYPES:
        return f"{subject} must be a number"
    if err_type in _BOOL_TYPES:
        return f"{subject} must be true or false"
    if err_type == "string_type":
        return f"{subject} must be text"
    if err_type == "string_pattern_mismatch":
        return f"{subject} has an invalid format"
    if err_type in _LIST_TYPES:
        return f"{subject} must be a list"
    if err_type == "dict_type":
        return f"{subject} must be an object"
    if err_type in _URL_TYPES:
        return f"{subject} must be a valid URL"
    if err_type in _UUID_TYPES:
        return f"{subject} must be a valid ID"
    if err_type == "json_invalid":
        return f"{label} must be valid JSON" if label else "Invalid JSON body"
    if err_type == "extra_forbidden":
        return f"{label} is not an allowed field" if label else "Unexpected field in request"

    # Fallback: never leak the Pydantic model class name.
    cleaned = _strip_validator_prefix(raw_msg)
    if model_title and model_title in cleaned:
        return f"{label} is invalid" if label else "Invalid request body"
    return f"{label}: {cleaned}" if label else cleaned


def format_validation_error(
    exc: ValidationError, *, max_errors: int = _DEFAULT_MAX_VALIDATION_ERRORS
) -> str:
    """Format a Pydantic ``ValidationError`` into concise, plain-English prose.

    Suitable for UI error banners, inline messages, JSON error responses, and
    single-line ``X-Toast-Message`` headers. Omits model class names,
    ``input_value`` dumps, ``[type=...]`` tags, and ``errors.pydantic.dev`` URLs.
    """
    errors = exc.errors(include_url=False)
    if not errors:
        return "Invalid request data"

    model_title = exc.title
    parts = list(
        dict.fromkeys(_format_single_error(err, model_title=model_title) for err in errors)
    )
    if max_errors > 0 and len(parts) > max_errors:
        shown = "; ".join(parts[:max_errors])
        return f"{shown} (+{len(parts) - max_errors} more)"
    return "; ".join(parts)


def validation_error_to_context(exc: ValidationError) -> ErrorContext:
    """Convert a Pydantic ``ValidationError`` to an ``Errors.validation`` context.

    Keeps the raw Pydantic diagnostic in ``message`` for server logs while
    setting ``user_message`` (and therefore ``display_message``, client JSON
    ``message``, and ``X-Toast-Message``) to plain-English prose.
    """
    return Errors.validation(
        message=str(exc),
        field=_first_error_field(exc),
        user_message=format_validation_error(exc),
    )


def _validate_body[T: BaseModel](schema: type[T], data: object) -> Result[T]:
    """Pydantic validation as a ``Result`` — the one seam every body parser ends in."""
    try:
        return Result.ok(schema.model_validate(data))
    except ValidationError as e:
        return Result.fail(validation_error_to_context(e))


#: Media types a browser form posts with. Everything else is read as JSON.
FORM_MEDIA_TYPES = frozenset({"application/x-www-form-urlencoded", "multipart/form-data"})


def media_type_of(request: Request) -> str:
    """The Content-Type's media type alone — ``application/json; charset=utf-8`` → ``application/json``."""
    return request.headers.get("content-type", "").split(";")[0].strip().lower()


async def parse_body[T: BaseModel](
    request: Request,
    schema: type[T],
) -> Result[T]:
    """Parse the request body into a Pydantic model by its ``Content-Type``.

    One write door serves two caller kinds: an API client posts JSON, and an HTMX
    form or button posts url-encoded (or multipart) — htmx encodes every body that
    way, whatever ``hx-headers`` claims. The header decides which reader runs, as it
    does in FastHTML's own parameter extraction: a form media type goes through
    :func:`parse_form_body` (a blank control read as its field's default or ``None``,
    ``list[T]`` fields split from the textarea string), anything else through
    :func:`parse_json_body`, where a JSON ``null`` stays ``null``. A body with
    no bytes at all is the empty field set, ``{}``, whatever type it declares — a
    bare POST with nothing to say — and the schema decides whether nothing is enough.

    Use this at a route both kinds reach (the CRUD factory's create/update, the admin
    account actions); a JSON-only API route may keep ``parse_json_body`` and a
    form-only UI route ``parse_form_body``.

    Example::

        parsed = await parse_body(request, TaskCreateRequest)
        if parsed.is_error:
            return Result.fail(parsed)
        req = parsed.value
    """
    if media_type_of(request) in FORM_MEDIA_TYPES:
        return await parse_form_body(request, schema)
    if not await request.body():
        return _validate_body(schema, {})
    return await parse_json_body(request, schema)


async def posted_form_values(request: Request, schema: type[BaseModel]) -> dict[str, str | None]:
    """What a form posted for each field of ``schema``, as text.

    The values a refused submit's re-render shows back (``FormFill.values``), so a
    refusal keeps what was typed. Each is the text its control sent, stripped, a blank
    one ``None``; a repeated key its last value (a checked box's ``"true"`` over its
    hidden ``"false"`` companion); a list field its values one per line, the shape its
    textarea renders. A field the form did not post is absent, and so is a key that
    names no field of ``schema`` (the CSRF token) or carries a file.
    """
    form = await request.form()
    list_fields = _list_field_names(schema)
    values: dict[str, str | None] = {}
    for key in form:
        if key not in schema.model_fields:
            continue
        if key in list_fields:
            lines = [
                item
                for value in form.getlist(key)
                if isinstance(value, str)
                for item in _split_list_input(value.strip())
            ]
            values[key] = "\n".join(lines) or None
            continue
        value = form[key]
        if isinstance(value, str):
            values[key] = value.strip() or None
    return values


def _list_field_names(schema: type[BaseModel]) -> set[str]:
    """Field names whose annotation is ``list[T]`` or ``Optional[list[T]]``.

    Mirrors FormGenerator's textarea-for-list mapping so list values posted as
    a single newline-delimited string can be split back into a list before
    Pydantic validation.
    """
    names: set[str] = set()
    for name, field in schema.model_fields.items():
        ann = field.annotation
        if ann is None:
            continue
        if get_origin(ann) is list:
            names.add(name)
            continue
        origin = get_origin(ann)
        if origin is Union or origin is types.UnionType:
            for arg in get_args(ann):
                if get_origin(arg) is list:
                    names.add(name)
                    break
    return names


def _blank_is_default_names(schema: type[BaseModel]) -> set[str]:
    """Field names whose blank control means the field's default.

    A field that has a default and whose type does not take ``None``: a blank control
    for one is read as the default, put in the body as if it had been chosen, so the
    field's validators read it as they read a chosen value. Every other blank is
    ``None`` (a list field's is gathered into a list first): a required field is
    refused, and a field whose type takes ``None`` gets ``None``, which on an edit form
    is the explicit clear. Keyed by field name, as the list fields are.
    """
    names: set[str] = set()
    for name, field in schema.model_fields.items():
        if field.is_required() or field.annotation is None:
            continue
        try:
            TypeAdapter(field.annotation).validate_python(None)
        except ValidationError:
            names.add(name)
    return names


def _split_list_input(value: str) -> list[str]:
    """Split a textarea string into trimmed, non-empty items — one per line.

    Lines are the one delimiter, because they are what the textarea renders a
    stored list back as (FormGenerator joins on newlines): a stored item that
    contains a comma must survive an unrelated save as one item.
    """
    if not value:
        return []
    return [p.strip() for p in value.splitlines() if p.strip()]


async def parse_form_body[T: BaseModel](
    request: Request,
    schema: type[T],
) -> Result[T]:
    """Parse form data into a Pydantic model, returning Result[T].

    Converts form fields to a dict (stripping strings, passing UploadFile through)
    then validates via Pydantic. A blank control for a field with a default whose type
    does not take ``None`` (a select left at its blank option, an empty number box) is
    read as that default, validated as if it had been chosen: a field validator that
    reads another field (a weekly habit targets one day) refuses a default that does
    not fit. Any other blank is ``None``, so a required field left blank is refused and
    an optional one is ``None``. Fields declared as ``list[T]`` (or
    ``Optional[list[T]]``) gather every value the key was posted with, each split from
    its textarea string into lines.

    Args:
        request: Starlette/FastHTML request
        schema: Pydantic model class to validate against

    Returns:
        Result.ok(model) on success, Result.fail(validation error) on failure

    Example::

        result = await parse_form_body(request, ReportGenerateRequest)
        if result.is_error:
            return result
        req = result.value
    """
    form = await request.form()
    list_fields = _list_field_names(schema)
    blank_is_default = _blank_is_default_names(schema)
    data: dict[str, Any] = {}
    for key in form:
        if key in list_fields:
            # A list arrives as one textarea string, or as the key repeated (a
            # checkbox group posts ``domains=tasks&domains=goals``): every value counts.
            data[key] = [
                item
                for value in form.getlist(key)
                if isinstance(value, str)
                for item in _split_list_input(value.strip())
            ]
            continue
        value = form[key]
        if isinstance(value, UploadFile):
            data[key] = value
        elif isinstance(value, str):
            stripped = value.strip()
            if stripped:
                data[key] = stripped
            elif key in blank_is_default:
                data[key] = schema.model_fields[key].get_default(call_default_factory=True)
            else:
                data[key] = None
        else:
            data[key] = value

    return _validate_body(schema, data)
