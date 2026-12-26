"""Generic Activity Domain UI route factory.

All 6 Activity Domains (Tasks, Goals, Habits, Events, Choices, Principles)
share the same 5-route pattern:

    /{domain}                — Page shell with HTMX loading placeholder
    /{domain}/content        — HTMX fragment: filter bar + list + stats bar
    /{domain}/list-fragment  — HTMX fragment: filtered list only (for filter updates)
    /{domain}/detail         — Detail page shell with HTMX loading placeholder
    /{domain}/detail/content — HTMX fragment: entity detail with connections

``create_activity_ui_routes`` generates all 5 routes from a config dataclass.

They also share the create / edit form pages:

    GET|POST /{domain}/create          — the new-entity form and its submit
    GET|POST /{domain}/edit?uid=...    — the edit form and its submit

``create_activity_form_routes`` generates those four from an ``ActivityFormConfig``.
A refused submit re-renders the form holding what was posted.

See: /docs/patterns/DOMAIN_ROUTE_CONFIG_PATTERN.md
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from functools import partial
from typing import TYPE_CHECKING, Protocol
from urllib.parse import urlencode

from fasthtml.common import FT, Div, FtResponse, HttpHeader, Redirect
from pydantic import BaseModel

from adapters.inbound.auth import require_authenticated_user
from adapters.inbound.csrf import csrf_protected
from adapters.inbound.fasthtml_types import Request
from adapters.inbound.form_helpers import parse_form_body, posted_form_values
from adapters.inbound.route_factories import refuse, refuse_not_found, refuse_unavailable
from core.models.enums.entity_enums import EntityType
from core.models.enums.neo_labels import NeoLabel
from core.utils.result_simplified import Result
from ui.activities._shared import CurriculumOriginField
from ui.activities.filter_bar import FILTER_CONFIGS, ActivityFilterBar, with_user_categories
from ui.activities.nav import render_activity_sidebar_error, render_activity_sidebar_page
from ui.components import ButtonT
from ui.dual_track_card import render_dual_track_result
from ui.layouts.base_page import HtmlDocument
from ui.patterns import PageHeader
from ui.patterns.activity_form_helper import (
    NO_FILL,
    FormFill,
    PickedEntity,
    render_activity_form_block,
)
from ui.patterns.error_banner import render_error_banner, render_slot_error
from ui.patterns.loading import content_loading_placeholder
from ui.patterns.personal_header import personal_header_placeholder
from ui.primitives import ButtonLink

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Iterable, Mapping

    from adapters.inbound.fasthtml_types import RouteDecorator
    from core.models.shared.dual_track import DualTrackResult
    from core.models.type_hints import UserUID
    from core.ports import ConnectionFetchOperations
    from core.ports.query_types import EntityConnection
    from core.utils.list_view import ListView
    from core.utils.result_simplified import ErrorContext


# ============================================================================
# Configuration
# ============================================================================


class ActivityEntity(Protocol):
    """What the factory reads off an activity: its uid, its title and its curriculum
    origin."""

    @property
    def uid(self) -> str: ...

    @property
    def title(self) -> str: ...

    @property
    def source_path_step_uid(self) -> str | None: ...


class DualTrackAssess[L: StrEnum](Protocol):
    """A facade's per-entity dual-track assessment, as the results route calls it:
    the entity, its owner, the learner's level on the domain's scale, the reflection."""

    async def __call__(
        self, uid: str, user_uid: UserUID, level: L, /, *, user_evidence: str
    ) -> Result[DualTrackResult[L]]: ...


@dataclass(frozen=True)
class ActivityUIConfig[E: ActivityEntity, L: StrEnum = StrEnum]:
    """Configuration for a single Activity Domain's UI routes.

    Generic over the domain's entity ``E`` (``Task``, ``Goal``…) — every service
    method and component the config names is checked against it — and the level
    scale ``L`` the dual-track route rates on (``ProgressLevel``…; the default
    for domains without one).

    Captures all per-domain differences so the factory can generate
    identical route structures with domain-specific behavior.

    Attributes:
        entity_type: The domain's ``EntityType``. Every name the routes use comes
            from it: the URL segment (``plural_slug()``, e.g. "tasks"), the
            singular in ids and messages (its value, "task"), the page title
            (``get_plural_display_name()``), the label whose page views are the
            links the list card and the detail page show (ADR-090 §2), the
            filter bar (``FILTER_CONFIGS``) and the create page the header's
            button opens (``/{segment}/create``).
        list_view: The domain's list declaration — its groups, facets and sort
            orders (``core/utils/activity_list_views.py``). The page lists what it
            selects; the stat tiles count the same groups.
        page_facets: The facets of ``list_view`` the page reads from the query
            string, in filter-bar order, between ``status`` and ``sort_by``
            (``list_view.page_params`` names the parameters and their defaults).
        get_all: Service method (user_uid) -> Result[list[Entity]]
        get_owned: The facade's owner-checked read (uid, user_uid) -> Result[Entity] —
            the entity when the caller owns it, NOT_FOUND otherwise (ADR-085);
            ``verify_ownership``, or ``get_for_user`` where the facade hydrates
            derived fields the detail page shows (Habits)
        backend: ConnectionFetchOperations port for connection / source-PathStep fetching
        list_component: (filtered, connections_map) -> FT
        stats_component: (all_items) -> FT
        detail_component: (entity, connections) -> FT
        create_label: The header button's text; ``+ New {Title}`` when None.
        dual_track_assess: Per-entity dual-track assessment method, e.g.
            goals_service.intelligence.assess_progress_dual_track. When set, the
            factory registers POST /{domain}/dual-track/results (ADR-030). Called
            as (uid, user_uid, level, user_evidence=...). None for domains
            without a per-entity dual-track dimension (Tasks/Events/Choices are
            user-level — surfaced on the Self Check-In page instead).
        dual_track_level_enum: The StrEnum the user self-rates with (ProgressLevel
            / ConsistencyLevel / AlignmentLevel).
        dual_track_label: Card title noun, e.g. "Progress".
        list_categories: Search sub-service method (user_uid) -> Result[list[str]]
            returning the user's distinct category values (e.g.
            ``goals_service.search.list_user_categories``). When set, the content
            route rebuilds the filter bar's Category dropdown from live data via
            ``with_user_categories`` (dropped at 0-1 categories). None keeps the
            static filter config as-is.
    """

    entity_type: EntityType
    list_view: ListView[E]
    get_all: Callable[[UserUID], Awaitable[Result[list[E]]]]
    get_owned: Callable[[str, UserUID], Awaitable[Result[E]]]
    backend: ConnectionFetchOperations
    list_component: Callable[[list[E], dict[str, list[EntityConnection]]], FT]
    stats_component: Callable[[list[E]], FT]
    detail_component: Callable[[E, list[EntityConnection]], FT]
    page_facets: tuple[str, ...] = ()
    create_label: str | None = None
    # Dual-track per-entity self-assessment (ADR-030) — optional
    dual_track_assess: DualTrackAssess[L] | None = None
    dual_track_level_enum: type[L] | None = None
    dual_track_label: str = ""
    # Live category options for the filter bar — optional
    list_categories: Callable[[UserUID], Awaitable[Result[list[str]]]] | None = None


class Titled(Protocol):
    """An entity a picker can name."""

    @property
    def title(self) -> str: ...


# A picker's title source: (uid, requesting user) -> the title, or None.
type TitleRead = Callable[[str, UserUID], Awaitable[str | None]]


def title_read[T: Titled](read: Callable[[str, UserUID], Awaitable[Result[T]]]) -> TitleRead:
    """A picker's title source from a facade's read scoped to the requesting user
    (``get_visible_to_user``): a uid that names another user's entity has no title."""

    async def title(uid: str, user_uid: UserUID) -> str | None:
        result = await read(uid, user_uid)
        return result.value.title if result.is_ok else None

    return title


@dataclass(frozen=True)
class ActivityFormConfig[E: ActivityEntity, C: BaseModel, U: BaseModel, I]:
    """One Activity Domain's create / edit form pages.

    Generic over the entity ``E``, its create request ``C``, its update request ``U``
    and the update intent ``I`` that request builds (ADR-066) — the service methods
    are checked against all four.

    Attributes:
        create_request: The Pydantic model the create form posts.
        update_request: The Pydantic model the edit form posts.
        to_intent: ``update_request``'s ``to_intent`` — the typed intent built from the
            fields the form posted. A field the form does not render stays unset and is
            not written; a control posted blank is an explicit clear.
        create: The facade's create (request, user_uid) -> Result[Entity].
        update: The facade's update (uid, intent) -> Result[Entity].
        get_owned: The facade's owner-checked read (uid, user_uid) -> Result[Entity]
            guarding both edit routes (``verify_ownership``).
        create_form: (fill) -> the create form.
        edit_form: (entity, fill) -> the edit form.
        picker_titles: The forms' EntityPicker fields, each with the read its
            selection's title comes from (``title_read``). Empty for a domain whose
            forms have no picker.
        stored_picks: The edit form's pickers, each with the read of the uid its edge
            holds: (entity uid) -> Result[uid or None] (a picker field is graph-native,
            not a property). ``None`` is a read that found no edge; a read that fails
            refuses the page instead of rendering an empty picker, which the next
            submit would post as an explicit clear. Empty for a domain whose edit form
            has no picker.
    """

    create_request: type[C]
    update_request: type[U]
    to_intent: Callable[[U], I]
    create: Callable[[C, UserUID], Awaitable[Result[E]]]
    update: Callable[[str, I], Awaitable[Result[E]]]
    get_owned: Callable[[str, UserUID], Awaitable[Result[E]]]
    create_form: Callable[[FormFill], FT]
    edit_form: Callable[[E, FormFill], FT]
    picker_titles: Mapping[str, TitleRead] = field(default_factory=dict)
    stored_picks: Mapping[str, Callable[[str], Awaitable[Result[str | None]]]] = field(
        default_factory=dict
    )

    def __post_init__(self) -> None:
        untitled = sorted(set(self.stored_picks) - set(self.picker_titles))
        if untitled:
            raise ValueError(f"stored_picks names pickers with no picker_titles entry: {untitled}")


def _some_outside_every_category[E](
    list_view: ListView[E], items: list[E], categories: list[str]
) -> bool:
    """Whether an item belongs to none of ``categories``: it holds no category."""
    in_category = list_view.facets.get("category")
    if in_category is None:
        return False
    return any(not any(in_category(item, word) for word in categories) for item in items)


@dataclass(frozen=True)
class _FilteredView[E]:
    """One read of a domain's list page: every item, the filtered slice, the
    slice's page links, and the filter values the request asked for."""

    all_items: list[E]
    filtered: list[E]
    connections_map: dict[str, list[EntityConnection]]
    param_values: dict[str, str]


# ============================================================================
# Route factory
# ============================================================================


def _bare_banner(message: str) -> FT:
    """The dual-track result slot's refusal body — a banner with no slot id (the card
    re-renders in place)."""
    return Div(render_error_banner(message))


def create_activity_ui_routes[E: ActivityEntity, L: StrEnum](
    rt: RouteDecorator,
    config: ActivityUIConfig[E, L],
) -> None:
    """Generate the standard 5-route UI pattern for an Activity Domain.

    The generated routes follow the shell-first pattern: page routes return
    immediately with a loading placeholder, then HTMX fragments load the
    actual content asynchronously.
    """
    domain = config.entity_type.plural_slug()
    singular = config.entity_type.value
    title = config.entity_type.get_plural_display_name()
    link_label = NeoLabel.from_entity_type(config.entity_type)
    filter_params = config.list_view.page_params(*config.page_facets)

    # ------------------------------------------------------------------
    # Shared data-loading helper (used by content + list-fragment routes)
    # ------------------------------------------------------------------

    async def _fetch_filtered(request: Request) -> Result[_FilteredView[E]]:
        """Auth, fetch all items, filter, fetch connections."""
        user_uid = require_authenticated_user(request)

        result = await config.get_all(user_uid)
        if result.is_error:
            return Result.fail(result)

        all_items = result.value

        param_values = {
            name: request.query_params.get(name, default) for name, default in filter_params
        }
        filtered = config.list_view.select_page(all_items, param_values)

        uids = [item.uid for item in filtered]
        connections_map = await config.backend.fetch_entity_connections(link_label, uids)

        return Result.ok(_FilteredView(all_items, filtered, connections_map, param_values))

    # ------------------------------------------------------------------
    # 1. Page shell: /{domain}
    # ------------------------------------------------------------------

    header_actions = ButtonLink(
        config.create_label or f"+ New {config.entity_type.get_display_name()}",
        href=f"/{domain}/create",
        cls=ButtonT.primary,
    )

    @rt(f"/{domain}")
    def page(request: Request) -> HtmlDocument:
        """Main page shell — content loads via HTMX."""
        require_authenticated_user(request)
        # The shell and its content fragment are two separate HTTP requests:
        # filter params in the page URL (stat-card links, bookmarks, the
        # HX-Push-Url below) must be explicitly re-forwarded or they are
        # silently dropped and the fragment renders with defaults.
        forwarded = {
            name: request.query_params[name]
            for name, _default in filter_params
            if name in request.query_params
        }
        fragment_url = f"/{domain}/content"
        if forwarded:
            fragment_url = f"{fragment_url}?{urlencode(forwarded)}"
        content = Div(
            PageHeader(title, actions=header_actions),
            content_loading_placeholder(fragment_url, f"{domain}-content"),
            personal_header_placeholder(),
            cls="space-y-6",
        )
        return render_activity_sidebar_page(content, active=domain, request=request)

    # ------------------------------------------------------------------
    # 2. Content fragment: /{domain}/content
    # ------------------------------------------------------------------

    @rt(f"/{domain}/content")
    async def content_fragment(request: Request) -> FT:
        """HTMX fragment: filter bar + list + stats bar."""
        read = await _fetch_filtered(request)
        if read.is_error:
            return Div(
                render_error_banner(read.expect_error().display_message),
                id=f"{domain}-content",
            )
        view = read.value

        filter_config = FILTER_CONFIGS[config.entity_type]
        if config.list_categories is not None:
            user_uid = require_authenticated_user(request)
            categories_result = await config.list_categories(user_uid)
            categories = categories_result.value if categories_result.is_ok else None
            filter_config = with_user_categories(
                filter_config,
                categories,
                some_have_none=_some_outside_every_category(
                    config.list_view, view.all_items, categories or []
                ),
            )

        return Div(
            ActivityFilterBar(filter_config, view.param_values),
            config.list_component(view.filtered, view.connections_map),
            config.stats_component(view.all_items),
            id=f"{domain}-content",
            cls="space-y-4",
        )

    # ------------------------------------------------------------------
    # 3. List fragment: /{domain}/list-fragment
    # ------------------------------------------------------------------

    @rt(f"/{domain}/list-fragment")
    async def list_fragment(request: Request) -> FT | tuple[FT, HttpHeader]:
        """HTMX fragment: filtered list only (for filter bar updates)."""
        read = await _fetch_filtered(request)
        if read.is_error:
            return Div(
                render_error_banner(read.expect_error().display_message),
                id=f"{singular}-list",
            )
        view = read.value

        # Sync the browser URL with the applied filters so a filtered view is
        # bookmarkable and survives refresh (the page shell re-forwards the
        # params). Default-valued params are omitted to keep the URL canonical.
        non_default = {
            name: view.param_values[name]
            for name, default in filter_params
            if view.param_values[name] != default
        }
        page_url = f"/{domain}?{urlencode(non_default)}" if non_default else f"/{domain}"
        return (
            config.list_component(view.filtered, view.connections_map),
            HttpHeader("HX-Push-Url", page_url),
        )

    # ------------------------------------------------------------------
    # 4. Detail shell: /{domain}/detail
    # ------------------------------------------------------------------

    @rt(f"/{domain}/detail")
    def detail_page(request: Request) -> HtmlDocument:
        """Detail page shell — content loads via HTMX."""
        require_authenticated_user(request)
        uid = request.query_params.get("uid", "")
        if not uid:
            return render_activity_sidebar_page(
                Div(render_error_banner(f"Missing {singular} UID")),
                active=domain,
                request=request,
            )
        content = Div(
            content_loading_placeholder(
                f"/{domain}/detail/content?uid={uid}", f"{singular}-detail-content"
            ),
        )
        return render_activity_sidebar_page(content, active=domain, request=request)

    # ------------------------------------------------------------------
    # 5. Detail content fragment: /{domain}/detail/content
    # ------------------------------------------------------------------

    @rt(f"/{domain}/detail/content")
    async def detail_content_fragment(request: Request) -> FT | FtResponse:
        """HTMX fragment: entity detail with connections."""
        user_uid = require_authenticated_user(request)
        uid = request.query_params.get("uid", "")
        slot = partial(render_slot_error, f"{singular}-detail-content")

        if not uid:
            return refuse_not_found(slot(f"Missing {singular} UID"))

        # The one read on the detail page: the shell only echoes the uid into this
        # URL. A foreign uid and a missing one answer the same rendered 404; a
        # backend failure keeps its own status.
        owned = await config.get_owned(uid, user_uid)
        if owned.is_error:
            return refuse(owned.expect_error(), slot, config.entity_type.get_display_name())
        entity = owned.value

        connections_map = await config.backend.fetch_entity_connections(link_label, [entity.uid])
        connections = connections_map.get(entity.uid, [])

        body = config.detail_component(entity, connections)

        # Surface curriculum origin: activities spawned by engaging a PathStep
        # carry source_path_step_uid. User-created activities leave it None.
        if entity.source_path_step_uid:
            source_ps = await config.backend.fetch_source_pathstep(
                entity.source_path_step_uid, user_uid
            )
            if source_ps:
                return Div(CurriculumOriginField(source_ps["uid"], source_ps["title"]), body)

        return body

    # ------------------------------------------------------------------
    # 6. Dual-track results fragment: /{domain}/dual-track/results (ADR-030)
    #    Registered only for domains with a per-entity dual-track dimension
    #    (Goals/Habits/Principles). Computes + persists a perception-gap
    #    check-in, then swaps in the gap card + refreshed trend.
    # ------------------------------------------------------------------

    if config.dual_track_assess is not None and config.dual_track_level_enum is not None:
        dual_track_assess = config.dual_track_assess
        level_enum = config.dual_track_level_enum

        @rt(f"/{domain}/dual-track/results", methods=["POST"])
        @csrf_protected
        async def dual_track_results(request: Request) -> FT | FtResponse:
            """HTMX POST: run + persist a per-entity dual-track assessment.

            POST (not GET) because it mutates — the assessment appends a check-in
            to the entity's dual_track_checkins. CSRF-protected so a check-in
            can't be written via a plain link / prefetch; skuel.js attaches the
            X-CSRF-Token header to every HTMX request.
            """
            user_uid = require_authenticated_user(request)
            uid = request.query_params.get("uid", "")
            form = await request.form()
            level_raw = str(form.get("level", ""))
            reflection = str(form.get("reflection", ""))

            if not uid:
                return refuse_not_found(Div(render_error_banner(f"Missing {singular} UID")))

            # Ownership: the refusal renders in the slot at the status it earns.
            owned = await config.get_owned(uid, user_uid)
            if owned.is_error:
                return refuse(
                    owned.expect_error(), _bare_banner, config.entity_type.get_display_name()
                )

            try:
                level = level_enum(level_raw)
            except ValueError:
                return Div(render_error_banner("Please choose a rating first."))

            assess_result = await dual_track_assess(uid, user_uid, level, user_evidence=reflection)
            if assess_result.is_error:
                return Div(render_error_banner(assess_result.expect_error().display_message))

            # Re-fetch so the trend includes the just-stored check-in.
            refreshed = await config.get_owned(uid, user_uid)
            checkins = (
                getattr(refreshed.value, "dual_track_checkins", ()) if refreshed.is_ok else ()
            )
            return render_dual_track_result(config.dual_track_label, assess_result.value, checkins)


# ============================================================================
# Form route factory
# ============================================================================


def create_activity_form_routes[E: ActivityEntity, L: StrEnum, C: BaseModel, U: BaseModel, I](
    rt: RouteDecorator,
    config: ActivityUIConfig[E, L],
    forms: ActivityFormConfig[E, C, U, I],
) -> None:
    """Generate an Activity Domain's create / edit form pages (four routes).

    htmx sends each form. A submit that validates and writes goes to the detail page.
    A refused one — a body the request model rejects, or a write the service refuses —
    answers the form block again, at the refusal's status: the banner over the form,
    holding what was posted (the typed values, and each picker's selection with its
    title read as the requesting user). htmx swaps it in where the block was.

    A POST that htmx did not send (a browser with scripting off) is answered with a
    redirect and never a page: the detail page when it wrote, the form's own address
    when it was refused, where the form starts again without what was typed. The
    browser then keeps no answer to a POST that it could show, or send again, under
    a later session.
    """
    domain = config.entity_type.plural_slug()
    singular = config.entity_type.value
    entity_name = config.entity_type.get_display_name()
    new_heading = f"New {entity_name}"

    def _form_page(request: Request, heading: str, form: FT) -> HtmlDocument:
        return render_activity_sidebar_page(
            Div(PageHeader(heading), render_activity_form_block(form), cls="space-y-6"),
            active=domain,
            request=request,
        )

    async def _picked(uids: Mapping[str, str | None], user_uid: UserUID) -> dict[str, PickedEntity]:
        """Each picker's selection among ``uids``, with its title."""
        picked: dict[str, PickedEntity] = {}
        for name, read_title in forms.picker_titles.items():
            uid = uids.get(name)
            if uid:
                picked[name] = PickedEntity(uid, await read_title(uid, user_uid))
        return picked

    async def _stored_picks(uid: str, names: Iterable[str]) -> Result[dict[str, str | None]]:
        """The uid the entity's edge holds for each edit-form picker in ``names``."""
        stored: dict[str, str | None] = {}
        for name in names:
            read = await forms.stored_picks[name](uid)
            if read.is_error:
                return Result.fail(read)
            stored[name] = read.value
        return Result.ok(stored)

    def _missing_uid(request: Request) -> HtmlDocument:
        return render_activity_sidebar_error(
            f"Missing {singular} UID", active=domain, request=request
        )

    def _refuse_owned(request: Request, error: ErrorContext) -> FtResponse:
        return refuse(
            error,
            partial(render_activity_sidebar_error, active=domain, request=request),
            entity_name,
        )

    # ------------------------------------------------------------------
    # Create form: GET /{domain}/create  +  POST /{domain}/create
    # ------------------------------------------------------------------

    @rt(f"/{domain}/create", methods=["GET"])
    def create_page(request: Request) -> HtmlDocument:
        """Render the new-entity form."""
        require_authenticated_user(request)
        return _form_page(request, new_heading, forms.create_form(NO_FILL))

    @rt(f"/{domain}/create", methods=["POST"])
    @csrf_protected
    async def create_submit(request: Request) -> FtResponse | Redirect:
        """Validate the form, create the entity, go to its detail page."""
        user_uid = require_authenticated_user(request)

        async def refused(error: ErrorContext) -> FtResponse | Redirect:
            if not request.headers.get("HX-Request"):
                return Redirect(f"/{domain}/create")
            values = await posted_form_values(request, forms.create_request)
            fill = FormFill(values=values, picked=await _picked(values, user_uid))
            return refuse_unavailable(
                render_activity_form_block(forms.create_form(fill), error.display_message), error
            )

        parsed = await parse_form_body(request, forms.create_request)
        if parsed.is_error:
            return await refused(parsed.expect_error())

        created = await forms.create(parsed.value, user_uid)
        if created.is_error:
            return await refused(created.expect_error())

        return Redirect(f"/{domain}/detail?uid={created.value.uid}")

    # ------------------------------------------------------------------
    # Edit form: GET /{domain}/edit?uid=...  +  POST /{domain}/edit?uid=...
    # ------------------------------------------------------------------

    @rt(f"/{domain}/edit", methods=["GET"])
    async def edit_page(request: Request) -> HtmlDocument | FtResponse:
        """Render the edit form prefilled from an existing entity."""
        user_uid = require_authenticated_user(request)
        uid = request.query_params.get("uid", "")
        if not uid:
            return _missing_uid(request)

        owned = await forms.get_owned(uid, user_uid)
        if owned.is_error:
            return _refuse_owned(request, owned.expect_error())
        entity = owned.value

        stored = await _stored_picks(uid, forms.stored_picks)
        if stored.is_error:
            return _refuse_owned(request, stored.expect_error())
        fill = FormFill(picked=await _picked(stored.value, user_uid))
        return _form_page(request, f"Edit: {entity.title}", forms.edit_form(entity, fill))

    @rt(f"/{domain}/edit", methods=["POST"])
    @csrf_protected
    async def edit_submit(request: Request) -> FtResponse | Redirect:
        """Validate the form, apply updates, go to the detail page."""
        user_uid = require_authenticated_user(request)
        htmx = bool(request.headers.get("HX-Request"))
        uid = request.query_params.get("uid", "")
        if not uid:
            if not htmx:
                return Redirect(f"/{domain}/edit")
            return refuse_not_found(render_activity_form_block(None, f"Missing {singular} UID"))
        # Where the form is: a refused POST that htmx did not send goes back to it,
        # and that GET answers a foreign or missing uid as it always does.
        edit_page_address = f"/{domain}/edit?{urlencode({'uid': uid})}"

        def refuse_owned(error: ErrorContext) -> FtResponse | Redirect:
            if not htmx:
                return Redirect(edit_page_address)
            return refuse(error, partial(render_activity_form_block, None), entity_name)

        # Ownership before the body is read: a foreign uid answers the same 404
        # whatever was posted.
        owned = await forms.get_owned(uid, user_uid)
        if owned.is_error:
            return refuse_owned(owned.expect_error())
        entity = owned.value

        async def refused(error: ErrorContext) -> FtResponse | Redirect:
            if not htmx:
                return Redirect(edit_page_address)
            values = await posted_form_values(request, forms.update_request)
            # An edit-form picker the body did not name keeps the selection the
            # entity's edge holds — only a picker posted blank renders empty, since an
            # empty picker posts an explicit clear on the next submit. A body that
            # names every picker reads no edge.
            uids: Mapping[str, str | None] = values
            unposted = [name for name in forms.stored_picks if name not in values]
            if unposted:
                stored = await _stored_picks(uid, unposted)
                if stored.is_error:
                    return refuse_owned(stored.expect_error())
                uids = {**stored.value, **values}
            fill = FormFill(values=values, picked=await _picked(uids, user_uid))
            return refuse_unavailable(
                render_activity_form_block(forms.edit_form(entity, fill), error.display_message),
                error,
            )

        parsed = await parse_form_body(request, forms.update_request)
        if parsed.is_error:
            return await refused(parsed.expect_error())

        # ADR-066: the intent carries only the fields the form posted. One the form
        # does not render is absent from the body and stays unset — untouched. Every
        # control the form does render posts on each submit, so "off" is expressible:
        # a cleared picker arrives as "", which parse_form_body maps to None (the
        # explicit clear a facade turns into an edge deletion), and an unchecked box
        # arrives as its hidden "false" companion.
        # Pinned by tests/unit/adapters/test_edit_form_edge_clear.py.
        updated = await forms.update(uid, forms.to_intent(parsed.value))
        if updated.is_error:
            return await refused(updated.expect_error())

        return Redirect(f"/{domain}/detail?{urlencode({'uid': uid})}")
