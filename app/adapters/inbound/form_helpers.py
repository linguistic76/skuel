"""
Form data extraction helpers for type-safe FastHTML form handling.

FastHTML form data can return str | UploadFile | None for any field.
These helpers provide type-safe extraction with proper type guards.

Also provides the request-body readers (``parse_body``, ``parse_json_body``,
``parse_form_body``) that validate a body into a Pydantic model as a ``Result``.
"""

import json
import types
from typing import Any, Union, get_args, get_origin

from pydantic import BaseModel, TypeAdapter, ValidationError
from starlette.datastructures import UploadFile

from adapters.inbound.fasthtml_types import Request
from core.utils.result_simplified import Errors, Result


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
    try:
        body = await read_json_body(request)
    except ValueError:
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


def _validate_body[T: BaseModel](schema: type[T], data: object) -> Result[T]:
    """Pydantic validation as a ``Result`` — the one seam every body parser ends in."""
    try:
        return Result.ok(schema.model_validate(data))
    except ValidationError as e:
        return Result.fail(Errors.validation(str(e), field="body"))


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
