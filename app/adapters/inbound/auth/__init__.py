"""
HTTP Authentication Adapters for SKUEL
=======================================

Session management and role-based access control decorators.
These are HTTP-coupled (Starlette Request/Response) and belong in the adapter layer.

Framework-free auth utilities (password hashing, graph auth) remain in core/auth/.

Quick Start:
    ```python
    from adapters.inbound.auth import get_current_user, require_auth, require_admin
    ```
"""

from adapters.inbound.auth.context_middleware import AuthContextMiddleware
from adapters.inbound.auth.return_path import (
    RETURN_PATH_MAX,
    SIGN_IN_PATH,
    local_return_path,
    sign_in_address,
)
from adapters.inbound.auth.roles import (
    check_role_permission,
    get_user_role,
    make_service_getter,
    require_admin,
    require_role,
    require_teacher,
)
from adapters.inbound.auth.session import (
    UserUID,
    clear_current_user,
    get_current_user,
    get_is_admin,
    get_is_teacher,
    get_session_data,
    get_session_middleware_config,
    is_authenticated,
    require_auth,
    require_authenticated_user,
    set_current_user,
    set_session_data,
)

__all__ = [
    # Type aliases
    "UserUID",
    # Middleware
    "AuthContextMiddleware",
    # Session management
    "clear_current_user",
    "get_current_user",
    "get_is_admin",
    "get_is_teacher",
    "get_session_data",
    "get_session_middleware_config",
    "is_authenticated",
    "require_auth",
    "require_authenticated_user",
    "set_current_user",
    "set_session_data",
    # Where a sign-in returns its reader
    "RETURN_PATH_MAX",
    "SIGN_IN_PATH",
    "local_return_path",
    "sign_in_address",
    # Role-based access control
    "check_role_permission",
    "get_user_role",
    "make_service_getter",
    "require_admin",
    "require_role",
    "require_teacher",
]
