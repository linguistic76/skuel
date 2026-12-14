"""Tasks UI routes.

Provides the read-focused task list view at /tasks and detail view at /tasks/detail.
Tasks enter via YAML upload; this UI shows them with status controls,
priority, cross-domain connections, and EntityRelationshipsSection.

Also registers the create / edit forms (``GET|POST /tasks/create``,
``GET|POST /tasks/edit``) which use ``ui/activities/tasks_form.py`` to render
:class:`~ui.patterns.form_generator.FormGenerator` with
:class:`~ui.patterns.entity_picker.EntityPicker` widgets for the cross-domain
pickers (``parent_uid``, ``contributes_to_goal_uids`` on create, and the habit picker). The habit
picker collects user input that the service routes to a
``(Task)-[:REINFORCES_HABIT]->(Habit)`` edge (graph-native, not a property).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from fasthtml.common import FT
from starlette.responses import Response

from adapters.inbound.activity_ui_factory import (
    ActivityFormConfig,
    ActivityUIConfig,
    create_activity_form_routes,
    create_activity_ui_routes,
    title_read,
)
from adapters.inbound.auth import require_authenticated_user
from adapters.inbound.csrf import csrf_protected
from adapters.inbound.fasthtml_types import Request
from adapters.inbound.route_factories import require_owned_entity
from core.models.enums.neo_labels import NeoLabel
from core.models.task.task_request import TaskCreateRequest, TaskUpdateRequest
from core.models.type_hints import UserUID
from core.utils.activity_list_views import TASK_LIST_VIEW
from core.utils.result_simplified import Result
from ui.activities.filter_bar import FILTER_CONFIGS
from ui.activities.tasks_form import TaskCreateForm, TaskEditForm
from ui.activities.tasks_views import (
    DependencyListFragment,
    SubtaskListFragment,
    TaskDetailView,
    TaskList,
    TaskStatsBar,
)

if TYPE_CHECKING:
    from collections.abc import Mapping

    from adapters.inbound.fasthtml_types import RouteDecorator
    from core.models.task.task import Task
    from core.ports import ConnectionFetchOperations
    from core.services.goals_service import GoalsService
    from core.services.habits_service import HabitsService
    from core.services.tasks_service import TasksService


def create_tasks_ui_routes(
    rt: RouteDecorator,
    tasks_service: TasksService,
    connection_fetch_backend: ConnectionFetchOperations,
    goals_service: GoalsService,
    habits_service: HabitsService,
) -> None:
    """Register Tasks UI routes (list/detail + create/edit forms)."""
    config = ActivityUIConfig(
        domain_name="tasks",
        domain_singular="task",
        page_title="Tasks",
        list_view=TASK_LIST_VIEW,
        page_facets=("priority",),
        get_all=tasks_service.get_user_tasks,
        get_owned=tasks_service.verify_ownership,
        backend=connection_fetch_backend,
        link_label=NeoLabel.TASK,
        filter_config=FILTER_CONFIGS["tasks"],
        list_component=TaskList,
        stats_component=TaskStatsBar,
        detail_component=TaskDetailView,
        create_href="/tasks/create",
    )
    create_activity_ui_routes(rt, config)

    async def stored_picks(task: Task) -> Result[Mapping[str, str | None]]:
        """The habit the edit form's picker starts from: the task's REINFORCES_HABIT edge."""
        reinforced = await tasks_service.get_reinforced_habit(task.uid)
        if reinforced.is_error:
            return Result.fail(reinforced)
        return Result.ok({"reinforces_habit_uid": reinforced.value})

    create_activity_form_routes(
        rt,
        config,
        ActivityFormConfig(
            create_request=TaskCreateRequest,
            update_request=TaskUpdateRequest,
            to_intent=TaskUpdateRequest.to_intent,
            create=tasks_service.create_task,
            update=tasks_service.update_task,
            get_owned=tasks_service.verify_ownership,
            create_form=TaskCreateForm,
            edit_form=TaskEditForm,
            picker_titles={
                "parent_uid": title_read(tasks_service.get_visible_to_user),
                "contributes_to_goal_uids": title_read(goals_service.get_visible_to_user),
                "reinforces_habit_uid": title_read(habits_service.get_visible_to_user),
            },
            stored_picks=stored_picks,
        ),
    )

    # ------------------------------------------------------------------
    # Subtask fragments: GET /tasks/subtasks  +  POST /tasks/subtasks/add
    # ------------------------------------------------------------------

    @rt("/tasks/subtasks", methods=["GET"])
    async def subtasks_fragment(request: Request) -> FT | Response:
        """HTMX fragment: parent breadcrumb + child rows + quick-add form."""
        user_uid = require_authenticated_user(request)
        uid = request.query_params.get("uid", "")
        if not uid:
            return Response("Not found", status_code=404)

        # Nested under the detail page, which already refused a foreign uid — a
        # direct fetch answers a bare 404, as the dependencies fragment does.
        _task, refusal = await require_owned_entity(tasks_service, uid, user_uid, "Task")
        if refusal:
            return refusal

        parent_result = await tasks_service.get_parent_task(uid)
        parent = (
            parent_result.value
            if parent_result.is_ok
            and parent_result.value is not None
            and parent_result.value.user_uid == user_uid
            else None
        )

        children_result = await tasks_service.get_subtasks(uid)
        children = (
            [t for t in children_result.value if t.user_uid == user_uid]
            if children_result.is_ok
            else []
        )

        return SubtaskListFragment(uid, parent, children)

    @rt("/tasks/subtasks/add", methods=["POST"])
    @csrf_protected
    async def subtasks_add(request: Request) -> FT | Response:
        """Create a sub-task inline and return the refreshed subtask fragment."""
        user_uid = require_authenticated_user(request)

        form = await request.form()
        title = str(form.get("title", "")).strip()
        parent_uid = str(form.get("parent_uid", "")).strip()

        _parent, refusal = await require_owned_entity(tasks_service, parent_uid, user_uid, "Task")
        if refusal:
            return refusal

        if title:
            create_req = TaskCreateRequest(title=title, parent_uid=parent_uid)
            await tasks_service.core.create_task(create_req, user_uid)

        grandparent_result = await tasks_service.get_parent_task(parent_uid)
        grandparent = (
            grandparent_result.value
            if grandparent_result.is_ok
            and grandparent_result.value is not None
            and grandparent_result.value.user_uid == user_uid
            else None
        )

        children_result = await tasks_service.get_subtasks(parent_uid)
        children = (
            [t for t in children_result.value if t.user_uid == user_uid]
            if children_result.is_ok
            else []
        )

        return SubtaskListFragment(parent_uid, grandparent, children)

    # ------------------------------------------------------------------
    # Dependency fragments (DEPENDS_ON): GET read + POST add/remove
    # ------------------------------------------------------------------

    async def _dependencies_view(uid: str, user_uid: UserUID, error: str | None = None) -> FT:
        """Fetch the task's owner-scoped DEPENDS_ON neighbours and render the fragment."""
        neighbors = await tasks_service.get_task_dependency_neighbors(uid, user_uid)
        value = neighbors.value if neighbors.is_ok else {"depends_on": [], "required_by": []}
        return DependencyListFragment(uid, value, error=error)

    @rt("/tasks/{uid}/dependencies", methods=["GET"])
    async def dependencies_fragment(request: Request, uid: str) -> FT | Response:
        """HTMX fragment: this task's DEPENDS_ON neighbours (both directions)."""
        user_uid = require_authenticated_user(request)
        owned = await tasks_service.verify_ownership(uid, user_uid)
        if owned.is_error:
            # Ownership contract: a task the caller does not own reads as 404, not a
            # 200 fragment — HTMX won't swap it, keeping foreign/missing indistinguishable.
            return Response("Not found", status_code=404)
        return await _dependencies_view(uid, user_uid)

    @rt("/tasks/{uid}/dependencies/add", methods=["POST"])
    @csrf_protected
    async def dependencies_add(request: Request, uid: str) -> FT | Response:
        """Add a ``(this)-[:DEPENDS_ON]->(target)`` edge, guarding ownership + cycles."""
        user_uid = require_authenticated_user(request)
        form = await request.form()
        target_uid = str(form.get("target_uid", "")).strip()

        # Guard the page's own task first (404, no leak on a foreign uid).
        owned = await tasks_service.verify_ownership(uid, user_uid)
        if owned.is_error:
            return Response("Not found", status_code=404)
        if not target_uid:
            return await _dependencies_view(uid, user_uid, error="Pick a task to depend on.")
        # Both endpoints must be owned by the caller (404-not-403).
        target_owned = await tasks_service.verify_ownership(target_uid, user_uid)
        if target_owned.is_error:
            return await _dependencies_view(uid, user_uid, error="That task was not found.")

        cycle = await tasks_service.would_create_dependency_cycle(uid, target_uid)
        if cycle.is_error or cycle.value:
            return await _dependencies_view(
                uid, user_uid, error="That dependency would create a cycle."
            )

        created = await tasks_service.create_task_dependency(uid, target_uid)
        if created.is_error:
            return await _dependencies_view(uid, user_uid, error="Could not add the dependency.")
        return await _dependencies_view(uid, user_uid)

    @rt("/tasks/{uid}/dependencies/remove", methods=["POST"])
    @csrf_protected
    async def dependencies_remove(request: Request, uid: str) -> FT | Response:
        """Remove a DEPENDS_ON edge, guarding ownership of both endpoints."""
        user_uid = require_authenticated_user(request)
        form = await request.form()
        dependent_uid = str(form.get("dependent_uid", "")).strip()
        blocks_uid = str(form.get("blocks_uid", "")).strip()

        owned = await tasks_service.verify_ownership(uid, user_uid)
        if owned.is_error:
            return Response("Not found", status_code=404)
        # Verify the caller owns both endpoints of the edge being unlinked.
        for endpoint in (dependent_uid, blocks_uid):
            endpoint_owned = await tasks_service.verify_ownership(endpoint, user_uid)
            if endpoint_owned.is_error:
                return await _dependencies_view(uid, user_uid, error="That task was not found.")

        removed = await tasks_service.delete_task_dependency(dependent_uid, blocks_uid)
        if removed.is_error:
            return await _dependencies_view(uid, user_uid, error="Could not remove the dependency.")
        return await _dependencies_view(uid, user_uid)
