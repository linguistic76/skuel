"""
HTTP Boundary Utilities
=======================

Implements the "Results internally, exceptions at boundaries" pattern.
Converts Result[T] to HTTP responses at route boundaries.

Key Principles:
- Services return Result[T] for all operations
- Backends return Result[T] for database operations
- Routes (boundaries) convert Results to HTTP responses or raise exceptions

See: /docs/patterns/ERROR_HANDLING.md
"""

import inspect
import time
from annotationlib import Format
from collections.abc import Awaitable, Callable, Coroutine, Mapping
from dataclasses import fields, is_dataclass
from functools import wraps
from types import MappingProxyType
from typing import Any, ParamSpec

from fasthtml.common import FT, Div, to_xml
from pydantic_core import to_jsonable_python
from starlette.exceptions import HTTPException
from starlette.responses import HTMLResponse, JSONResponse, PlainTextResponse, Response

from adapters.inbound.auth.roles import REQUEST_PARAM
from adapters.inbound.fasthtml_types import FastHTMLApp, Request
from adapters.inbound.form_helpers import FORM_MEDIA_TYPES, media_type_of
from adapters.persistence.neo4j.neo4j_mapper import EMBEDDING_OWNED_PROPERTIES
from core.config.settings import get_settings
from core.models.entity import Entity
from core.utils.logging import get_logger
from core.utils.result_simplified import ErrorCategory, ErrorContext, Errors, Result
from ui.layouts.base_page import HtmlDocument
from ui.patterns.error_banner import render_error_banner

logger = get_logger(__name__)

P = ParamSpec("P")


# boundary: json-serialization — these helpers sit at the Result[T]→HTTP edge where
# T is genuinely erased: the input is whatever value any service returned (frozen
# domain dataclass, Pydantic model, dict, list, scalar) and the output is whatever
# JSON-basic shape it maps to. No concrete type can name either side.
def _unwrap_unserializable(value: Any) -> Any:
    """Fallback for types ``to_jsonable_python`` can't serialize natively.

    ``Entity.metadata`` exposes a read-only top-level ``MappingProxyType``
    view; unwrap mapping proxies to plain dicts (the result is re-processed
    recursively). Anything else is a genuine type-design problem — raise so
    the boundary safety-net logs it.
    """
    if isinstance(value, MappingProxyType):
        return dict(value)
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


#: The embedding writer's properties that ``Entity`` declares as fields: ``embedding``,
#: ``embedding_model`` and ``embedding_updated_at``. A JSON read carries none of them.
#: The vector alone is 1,024 floats, about 14 KB a row, and no client reads any of the
#: three. The domain model keeps them, because ``BaseAIService._rank_similar_entities``
#: reads ``entity.embedding``.
ENTITY_EMBEDDING_FIELDS: frozenset[str] = EMBEDDING_OWNED_PROPERTIES & frozenset(
    entity_field.name for entity_field in fields(Entity)
)


def _without_embedding_fields(value: Any) -> Any:  # boundary: json-serialization
    """``value`` with each ``Entity`` in it turned into its fields minus the embedding ones.

    An ``Entity`` becomes a dict of its other fields. A container or a dataclass is
    rebuilt only when something inside it changed, so a value that holds no
    ``Entity`` comes back as the same object and serializes exactly as it would have.
    A Pydantic model is not entered.
    """
    if isinstance(value, Entity):
        return {
            entity_field.name: _without_embedding_fields(getattr(value, entity_field.name))
            for entity_field in fields(value)
            if entity_field.name not in ENTITY_EMBEDDING_FIELDS
        }
    if isinstance(value, Mapping):
        mapped = {key: _without_embedding_fields(item) for key, item in value.items()}
        return mapped if any(mapped[key] is not value[key] for key in mapped) else value
    if isinstance(value, list | tuple | set | frozenset):
        items = [_without_embedding_fields(item) for item in value]
        return items if any(a is not b for a, b in zip(items, value, strict=True)) else value
    if is_dataclass(value) and not isinstance(value, type):
        named = {
            data_field.name: _without_embedding_fields(getattr(value, data_field.name))
            for data_field in fields(value)
        }
        changed = any(named[name] is not getattr(value, name) for name in named)
        return named if changed else value
    return value


def jsonable_content(content: Any) -> Any:  # boundary: json-serialization (see above)
    """Convert a service-layer value into JSON-safe Python.

    Handles the frozen domain dataclasses, Pydantic models, enums, datetimes,
    tuples, and nested containers that ``Result[T]`` values carry — Starlette's
    ``JSONResponse`` only accepts plain JSON types. Every ``Entity`` in the value
    leaves out ``ENTITY_EMBEDDING_FIELDS``: the keys are absent, not null, so an
    embedded entity's response does not read as one that has no embedding.
    """
    return to_jsonable_python(_without_embedding_fields(content), fallback=_unwrap_unserializable)


def json_response_carries(content: Any) -> bool:  # boundary: json-serialization (see above)
    """Whether a JSON response can be built from ``content``.

    For a door that stores a client's JSON as text and later sends it back parsed. The
    text holds more than a response sends: Python's JSON writes ``NaN`` and ``Infinity``,
    escapes a lone surrogate, and nests deeper than ``to_jsonable_python`` goes. This builds
    the response the way ``result_to_response`` does and answers whether it could, so the
    door can refuse the value before it is stored. Depth counts from the response's top:
    pass the value placed as the read will hold it.
    """
    try:
        JSONResponse(content=jsonable_content(content))
    except ValueError, RecursionError:
        return False
    return True


# ============================================================================
# BOUNDARY CONVERTERS - For Routes/Adapters
# ============================================================================


def result_to_response[T](result: Result[T], success_status: int = 200) -> Response:
    """
    Convert a Result to an HTTP JSON response.
    Used at route boundaries to convert service Results to HTTP responses.

    Args:
        result: The Result from a service operation,
        success_status: HTTP status code for successful results

    Returns:
        JSONResponse with appropriate status code

    Note:
        If result.value is a dict with a '_headers' key, those headers will be
        added to the response and the '_headers' key will be removed from the content.
        This allows services to specify custom headers (e.g., toast notifications):

        return Result.ok({
            "task": task_data,
            "_headers": {
                "X-Toast-Message": "Task created successfully",
                "X-Toast-Type": "success"
            }
        })
    """
    if result.is_ok:
        content = result.value

        # Result[FT] handlers (the documented fragment convention) render as
        # HTML — jsonable_content cannot serialize FT nodes, so without this
        # branch every Result-wrapped fragment 500'd on SUCCESS.
        if isinstance(content, FT):
            return HTMLResponse(to_xml(content), status_code=success_status)

        headers = {}

        # Extract _headers if present in dict response
        if isinstance(content, dict) and "_headers" in content:
            headers = content.pop("_headers")

        response = JSONResponse(content=jsonable_content(content), status_code=success_status)

        # Add custom headers
        for key, value in headers.items():
            response.headers[key] = _header_safe(value)

        return response

    # Map error categories to HTTP status codes
    error = result.expect_error()
    status_code = status_for_error(error)

    # Return client-safe error context (no stack traces or internal details)
    response = JSONResponse(content=error.to_client_dict(), status_code=status_code)
    response.headers["X-Toast-Message"] = _header_safe(error.display_message)
    response.headers["X-Toast-Type"] = "error"

    return response


def _header_safe(value: str) -> str:
    """Coerce a header value to latin-1 and a single line (RFC 9110).

    Error messages flow into X-Toast-Message verbatim; one em-dash must degrade
    the toast character, not 500 the whole response. Newlines are just as
    fatal: a multi-line Pydantic validation message in a header makes uvicorn
    drop the connection with NO response ("Invalid HTTP header value"), so
    CR/LF and other control characters collapse to spaces.
    """
    single_line = "".join(ch if ch == "\t" or (ch >= " " and ch != "\x7f") else " " for ch in value)
    return single_line.encode("latin-1", "replace").decode("latin-1")


def result_to_exception[T](result: Result[T]) -> T:
    """
    Unwrap a Result or raise an exception if it's an error.
    Used at boundaries when exception handling is preferred.

    Args:
        result: The Result to unwrap,

    Returns:
        The value if successful

    Raises:
        RuntimeError: If the result is an error
    """
    if result.is_ok:
        return result.value
    # Convert error context to exception
    error = result.expect_error()
    raise RuntimeError(f"{error.category.value}: {error.message}")


def boundary_handler(
    success_status: int = 200,
) -> Callable[[Callable[P, Awaitable[Any]]], Callable[P, Coroutine[Any, Any, Any]]]:
    """
    Decorator for route handlers that automatically converts Results to responses.

    Typed with ParamSpec to preserve the wrapped function's parameter signature,
    enabling mypy to check call sites properly.

    Usage:
        @boundary_handler()
        async def create_task(request):
            result = await task_service.create(...)  # Returns Result[Task]
            return result  # Automatically converted to response
    """

    def decorator(
        func: Callable[P, Awaitable[Any]],
    ) -> Callable[P, Coroutine[Any, Any, Any]]:
        @wraps(func)
        async def wrapper(*args: P.args, **kwargs: P.kwargs) -> Any:
            try:
                result = await func(*args, **kwargs)

                # If it's a Result, convert to response
                if isinstance(result, Result):
                    return result_to_response(result, success_status)

                # Otherwise return as-is (e.g. FastHTML FT nodes for UI routes)
                return result

            except HTTPException:
                raise  # Let Starlette handle with correct status code (e.g. 401)
            except Exception as e:  # safety-net: API boundary — catch-all after HTTPException
                # Log full error for debugging (server-side only)
                logger.error(f"Unexpected error in {func.__name__}: {e}", exc_info=True)
                # Return generic message — never expose exception details to clients
                return JSONResponse({"error": "An internal error occurred"}, status_code=500)

        return wrapper

    return decorator


#: A page route's shell: the builder its success path calls, handed the request
#: and the page's content (``BasePage`` with its ``active_page``, or a section's
#: sidebar page through a small named function).
PageShell = Callable[[Request, FT], HtmlDocument]


def ui_boundary_handler(
    message: str,
    fragment_id: str | None = None,
    *,
    page: PageShell | None = None,
) -> Callable[[Callable[P, Any]], Callable[P, Any]]:
    """
    Decorator for UI route handlers: unexpected exceptions render an error banner.

    The HTML sibling of ``boundary_handler``. UI and HTMX-fragment routes return
    FT nodes, so an unexpected exception must surface as a user-facing banner
    (``render_error_banner``), not a JSON error body. Technical details are
    rendered only in debug mode (``get_settings().application.debug``) — the
    single place that wiring lives now.

    The banner answers in the shape the route answers on success: a fragment's
    banner is the fragment (wrapped in its ``fragment_id`` when the swap replaces
    that element), and a page's banner renders inside the page's own shell,
    built by the same ``page`` helper its success path calls — so the two cannot
    drift apart. Should that shell itself fail, the bare banner answers.

    ``HTTPException`` is always re-raised so auth guards keep their semantics:
    ``require_authenticated_user`` inside a handler still produces a 401/login
    redirect instead of a 200 with an error banner.

    Args:
        message: User-facing banner text; also prefixes the server-side log line.
        fragment_id: When set, the banner is wrapped in ``Div(..., id=fragment_id)``
            so an HTMX swap still targets the right element on failure.
        page: A page route's shell, called as ``page(request, banner)``. The
            handler must take a ``request`` parameter; a route is a fragment or a
            page, so ``page`` and ``fragment_id`` together are refused.

    Usage:
        @rt("/reports/progress-list")
        @ui_boundary_handler("Error loading progress reports", fragment_id="progress-list")
        async def progress_list_fragment(request: Request) -> FT:
            ...  # body needs no try/except scaffolding

        def _summary_page(request: Request, content: FT) -> HtmlDocument:
            return BasePage(content, title="Summary", request=request, active_page="insights")

        @rt("/summary")
        @ui_boundary_handler("Error loading the summary", page=_summary_page)
        async def summary(request: Request) -> FT:
            ...
            return _summary_page(request, render_summary(result.value))

    Works on both sync and async handlers (UI shells are often sync,
    fragments async).
    """
    if page is not None and fragment_id is not None:
        raise TypeError("ui_boundary_handler: a route is a page or a fragment, not both")

    def decorator(func: Callable[P, Any]) -> Callable[P, Any]:
        # Only the parameter names are read, so the annotations are never evaluated:
        # a handler may type a parameter with a TYPE_CHECKING-only import.
        signature = inspect.signature(func, annotation_format=Format.FORWARDREF)
        if page is not None and REQUEST_PARAM not in signature.parameters:
            raise TypeError(
                f"{func.__qualname__}: a page route's boundary builds its shell from "
                f"`{REQUEST_PARAM}`, which the handler does not take"
            )

        def render_failure(exc: Exception, *args: P.args, **kwargs: P.kwargs) -> FT | HtmlDocument:
            banner = render_error_banner(
                message,
                technical_details=str(exc),
                show_details=get_settings().application.debug,
            )
            if fragment_id:
                return Div(banner, id=fragment_id)
            if page is None:
                return banner
            # FastHTML calls a handler positionally, so the request is found by binding.
            try:
                request = signature.bind_partial(*args, **kwargs).arguments[REQUEST_PARAM]
                return page(request, banner)
            except Exception as shell_exc:  # safety-net: the page's own shell failed
                logger.error(
                    f"{message}: the shell of {func.__name__} failed too: {shell_exc}",
                    exc_info=shell_exc,
                )
                return banner

        def log_failure(exc: Exception) -> None:
            # exc_info=exc (not True): this helper runs outside the except frame (LOG014)
            logger.error(f"{message} in {func.__name__}: {exc}", exc_info=exc)

        if inspect.iscoroutinefunction(func):

            @wraps(func)
            async def async_wrapper(*args: P.args, **kwargs: P.kwargs) -> Any:
                try:
                    return await func(*args, **kwargs)
                except HTTPException:
                    raise  # Auth guards / redirects keep their status codes
                except Exception as e:  # safety-net: UI boundary — catch-all after HTTPException
                    log_failure(e)
                    return render_failure(e, *args, **kwargs)

            return async_wrapper

        @wraps(func)
        def sync_wrapper(*args: P.args, **kwargs: P.kwargs) -> Any:
            try:
                return func(*args, **kwargs)
            except HTTPException:
                raise  # Auth guards / redirects keep their status codes
            except Exception as e:  # safety-net: UI boundary — catch-all after HTTPException
                log_failure(e)
                return render_failure(e, *args, **kwargs)

        return sync_wrapper

    return decorator


#: Body media types FastHTML parses before a handler runs — a request that sent one
#: of these is a body-sending client, and its refusal answers in the API's shape.
_PARSED_BODY_MEDIA_TYPES = FORM_MEDIA_TYPES | {"application/json"}


def malformed_body_handler(request: Request, exc: Exception) -> Response:
    """Answer the framework's 400 for a body it could not read as a validation 400.

    FastHTML pre-parses the body during parameter extraction, BEFORE any handler
    runs, and refuses one it cannot read with ``HTTPException(400)`` — malformed
    JSON, a JSON array or scalar, a multipart body without a boundary or that the
    parser cannot frame, a required field that is absent. Starlette's form reader
    raises the same 400 when a handler reads such a body later. ``boundary_handler``
    re-raises every ``HTTPException`` by design, so this is the single chokepoint
    that gives those refusals the ``Errors.validation`` shape every API boundary
    emits, carrying the framework's own (client-safe) detail as the message.

    Registered by status code, so it is handed only 400s: the auth guards' 401 and
    403 never reach it. A 400 on a request that sent no body FastHTML parses (a
    page load missing a query parameter) keeps Starlette's plain-text rendering.

    Register via ``install_malformed_body_guard(app)`` (wired once at bootstrap in
    ``_create_web_app``).
    """
    if not isinstance(exc, HTTPException):
        raise exc  # a status-keyed handler is only handed HTTPExceptions
    if media_type_of(request) not in _PARSED_BODY_MEDIA_TYPES:
        return PlainTextResponse(exc.detail, status_code=exc.status_code, headers=exc.headers)
    return result_to_response(Result.fail(Errors.validation(exc.detail)))


def install_malformed_body_guard(app: FastHTMLApp) -> None:
    """Register the framework-400 → validation-400 handler on a FastHTML/Starlette app."""
    app.add_exception_handler(400, malformed_body_handler)


def status_for_error(error: ErrorContext) -> int:
    """Get appropriate HTTP status code for an error."""
    status_map = {
        ErrorCategory.VALIDATION: 400,
        ErrorCategory.FORBIDDEN: 403,
        ErrorCategory.NOT_FOUND: 404,
        ErrorCategory.BUSINESS: 422,
        ErrorCategory.DATABASE: 503,
        ErrorCategory.INTEGRATION: 502,
        ErrorCategory.SYSTEM: 500,
    }
    return status_map.get(error.category, 500)


# ============================================================================
# INSTRUMENTED BOUNDARY - Combines Prometheus metrics + Result[T] conversion
# ============================================================================


def instrument_with_boundary_handler(
    prometheus_metrics: Any,
    endpoint: str,
    success_status: int = 200,
) -> Callable[[Callable], Callable]:
    """
    Combined decorator that instruments HTTP requests AND converts Result[T] to JSONResponse.

    This integrates Prometheus instrumentation with SKUEL's boundary_handler pattern,
    tracking metrics while properly handling Result[T] return types.

    Args:
        prometheus_metrics: PrometheusMetrics instance
        endpoint: Endpoint path for metrics labels
        success_status: HTTP status code for successful results

    Returns:
        Decorated handler that tracks metrics and converts Results

    Example:
        @instrument_with_boundary_handler(metrics, "/api/tasks/create", success_status=201)
        async def create(request) -> Result[Task]:
            return await service.create(...)
    """

    def decorator(handler: Callable) -> Callable:
        @wraps(handler)
        async def wrapper(request, *args: Any, **kwargs: Any) -> Response:
            start_time = time.time()
            method = request.method
            status_code = success_status

            try:
                # Execute handler
                result = await handler(request, *args, **kwargs)

                # Convert Result[T] to JSONResponse
                if isinstance(result, Result):
                    response = result_to_response(result, success_status)
                    status_code = response.status_code
                else:
                    # If not a Result, assume it's already a response
                    response = result
                    resp_status = getattr(response, "status_code", None)
                    if resp_status is not None:
                        status_code = resp_status

                # Track successful request
                if prometheus_metrics:
                    prometheus_metrics.http.requests_total.labels(
                        method=method, endpoint=endpoint, status=status_code
                    ).inc()

                return response

            except Exception:  # safety-net: metrics must not crash request
                # Track failed request
                status_code = 500
                if prometheus_metrics:
                    prometheus_metrics.http.requests_total.labels(
                        method=method, endpoint=endpoint, status=status_code
                    ).inc()

                    prometheus_metrics.http.errors_total.labels(
                        method=method, endpoint=endpoint, status=status_code
                    ).inc()

                logger.error(
                    f"Request failed: {method} {endpoint}",
                    exc_info=True,
                    extra={"endpoint": endpoint, "method": method},
                )

                # Re-raise exception
                raise

            finally:
                # Always track latency
                if prometheus_metrics:
                    duration = time.time() - start_time
                    prometheus_metrics.http.request_duration.labels(
                        method=method, endpoint=endpoint
                    ).observe(duration)

        # Override return annotation to prevent FastHTML from trying to construct Result[T]
        wrapper.__annotations__["return"] = JSONResponse

        return wrapper

    return decorator
