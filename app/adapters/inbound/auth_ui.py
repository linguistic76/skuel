"""
Authentication UI Routes
=========================

Graph-native authentication UI with registration, login, and password reset.

Features:
- User registration with bcrypt password hashing
- Login with username/email via Neo4j
- Graph-native session management
- Admin-initiated password reset

Design:
- All authentication state lives in Neo4j
- Sessions stored as Neo4j nodes with audit trail
- No external authentication dependencies

Security:
- User switching removed entirely for security
- Password reset with secure tokens

Version: 2.1.0
Date: 2026-01-21
"""

import secrets
from typing import TYPE_CHECKING, Any

from fasthtml.common import FT, to_xml
from pydantic import SecretStr, ValidationError
from starlette.responses import HTMLResponse, RedirectResponse

from adapters.inbound.auth import (
    clear_current_user,
    get_current_user,
    is_authenticated,
    local_return_path,
    set_current_user,
)
from adapters.inbound.csrf import csrf_protected
from adapters.inbound.fasthtml_types import Request, RouteDecorator
from adapters.inbound.form_helpers import safe_form_bool, safe_form_string
from adapters.inbound.rate_limit import rate_limited_ip
from core.config.credential_store import get_credential
from core.models.auth import (
    ForgotPasswordRequest,
    LoginRequest,
    RegistrationRequest,
    ResetPasswordRequest,
)
from core.models.user.user import fold_username
from core.utils.logging import get_logger

# Import auth components
from ui.auth.components import AuthComponents
from ui.layouts.base_page import AuthPage, HtmlDocument

if TYPE_CHECKING:
    from core.ports import GraphAuthOperations

logger = get_logger("skuel.routes.auth_ui")


def _signup_invite_code() -> str | None:
    """The invite code signup requires, or None for open signup.

    Resolved through the credential funnel (keyring/encrypted store honored,
    env fallback for headless deployments) — a raw env read would silently
    run open signup on installs that store the code in the credential backend
    (Codex #794). Read per-request so the gate follows backend/env state.
    """
    return get_credential("SIGNUP_INVITE_CODE") or None


# Pydantic error types that mean "the user left this field blank". Keyed on the
# machine-stable ``type``, never the rendered message: a ``str`` min_length says
# "String should have at least 1 character" while the same constraint on a
# SecretStr field says "Value should have at least 1 item after validation" — a
# substring match on the prose silently stops recognising the secret fields.
_EMPTY_FIELD_ERROR_TYPES = frozenset({"missing", "string_too_short", "too_short"})


def _first_validation_error(e: ValidationError) -> str:
    """Extract a human-readable message from the first Pydantic validation error.

    Reads only ``type``, ``msg`` and ``loc``. The error's ``input`` key holds the
    raw submitted value — for a password field that is the plaintext — so it is
    never read here and the ValidationError itself is never logged.
    """
    first = e.errors()[0]
    msg = first.get("msg", "Validation error")
    # Pydantic prefixes model_validator messages with "Value error, "
    if msg.startswith("Value error, "):
        return msg[len("Value error, ") :]
    # Field-level errors — include the field name
    field = first.get("loc", ("",))[-1]
    if field:
        label = str(field).replace("_", " ").title()
        if first.get("type") in _EMPTY_FIELD_ERROR_TYPES:
            return f"{label} is required"
        return f"{label}: {msg}"
    return msg


def create_auth_ui_routes(
    rt: RouteDecorator,
    graph_auth: GraphAuthOperations,
    user_service: Any = None,
) -> None:
    """
    Create authentication UI routes.

    Routes:
    - GET /register - Show registration page
    - POST /register/submit - Process registration
    - GET /login - Show login page
    - POST /login/submit - Process login
    - GET /logout - Process logout
    - GET /forgot-password - Show password reset page
    - POST /forgot-password - Process password reset request
    - GET /reset-password - Show password reset form
    - POST /reset-password/submit - Process password reset

    Args:
        rt: Route decorator
        graph_auth: Graph authentication service
        user_service: Optional user service

    Returns:
        List of created routes
    """

    # ========================================================================
    # REGISTRATION
    # ========================================================================

    def _registration_page(error_message: str | None = None) -> HtmlDocument:
        """The registration page with the invite-code input when the gate is on."""
        return AuthPage(
            AuthComponents.render_registration_page(
                error_message=error_message,
                require_invite_code=_signup_invite_code() is not None,
            ),
            title="Create Account",
        )

    @rt("/register")
    def register_page(
        request: Request,
    ) -> HtmlDocument | RedirectResponse:
        """Show registration page"""
        # If already logged in, redirect to the landing
        if is_authenticated(request):
            return RedirectResponse("/today", status_code=303)

        return _registration_page()

    @rt("/register/submit", methods=["POST"])
    @csrf_protected
    @rate_limited_ip(bucket="register", per_ip=5, window_s=300)
    async def register_submit(request: Request) -> HtmlDocument | RedirectResponse:
        """Process registration with graph-native auth"""
        logger.info("POST /register/submit - Registration form submitted")
        try:
            form_data = await request.form()

            # Validate form data via Pydantic
            try:
                reg = RegistrationRequest(
                    username=safe_form_string(form_data.get("username")),
                    email=safe_form_string(form_data.get("email")),
                    display_name=safe_form_string(form_data.get("display_name")),
                    password=SecretStr(safe_form_string(form_data.get("password"))),
                    confirm_password=SecretStr(safe_form_string(form_data.get("confirm_password"))),
                    accept_terms=safe_form_bool(form_data.get("accept_terms")),
                    invite_code=safe_form_string(form_data.get("invite_code")),
                )
            except ValidationError as e:
                error_msg = _first_validation_error(e)
                logger.warning(f"Validation failed: {error_msg}")
                return _registration_page(error_message=error_msg)

            # Invite gate (SIGNUP_INVITE_CODE): checked BEFORE sign_up so a bad
            # code never creates an account. Unset env = open signup.
            # compare_digest keeps the check constant-time.
            required_code = _signup_invite_code()
            if required_code is not None and not secrets.compare_digest(
                reg.invite_code.encode(), required_code.encode()
            ):
                logger.warning(f"Registration rejected — invalid invite code for {reg.email}")
                return _registration_page(error_message="Invalid invite code")

            logger.info("All validation checks passed")

            # Check if graph_auth service is available
            if not graph_auth:
                logger.error("Graph auth service not available")
                return _registration_page(
                    error_message="Authentication service unavailable - please try again later"
                )

            # Register with graph-native auth
            logger.info(f"Registering user: {reg.username} ({reg.email})")
            auth_result = await graph_auth.sign_up(
                email=reg.email,
                password=reg.password.get_secret_value(),
                username=reg.username,
                display_name=reg.display_name,
            )

            if auth_result.is_error:
                error = auth_result.expect_error()
                logger.warning(f"Registration failed for {reg.email}: {error.message}")
                return _registration_page(error_message=error.display_message)

            user_data = auth_result.value
            logger.info(f"New user registered: {reg.username} ({user_data['user_uid']})")

            # Get client info for session
            ip_address = request.client.host if request.client else "unknown"
            user_agent = request.headers.get("user-agent", "unknown")

            # Auto-login after registration
            login_result = await graph_auth.sign_in(
                email=reg.email,
                password=reg.password.get_secret_value(),
                ip_address=ip_address,
                user_agent=user_agent,
            )

            if login_result.is_error:
                # Registration succeeded but auto-login failed - redirect to login
                logger.warning("Auto-login after registration failed")
                return RedirectResponse("/login?registered=true", status_code=303)

            session_data = login_result.value

            # Set session with token
            session = getattr(request, "session", None)
            if session is not None:
                session.clear()
            user = session_data["user"]
            set_current_user(
                request,
                user_uid=session_data["user_uid"],
                session_token=session_data["session_token"],
                is_admin=user.can_manage_users(),
                is_teacher=user.is_teacher(),
            )

            is_admin = user.can_manage_users()
            logger.info(
                f"User registered and logged in: {reg.username} "
                f"(admin={is_admin}, teacher={user.is_teacher()})"
            )
            return RedirectResponse("/today", status_code=303)

        except Exception as e:  # safety-net: HTTP error boundary
            logger.error(f"Registration error: {e}")
            return _registration_page(error_message="Registration failed, please try again.")

    # ========================================================================
    # LOGIN
    # ========================================================================

    @rt("/login")
    def login_page(
        request: Request,
    ) -> HTMLResponse | RedirectResponse:
        """The sign-in page; a reader already signed in goes on to ``next`` or the landing.

        ``next`` (the address a signed-out page navigation asked for) is judged by
        ``local_return_path``: a path on this site rides the form as a hidden field and the
        sign-in returns there; anything else is dropped.
        """
        next_path = local_return_path(request.query_params.get("next"))
        if is_authenticated(request):
            return RedirectResponse(next_path or "/today", status_code=303)

        # no-store: the hidden csrf_token must always reflect the current cookie; a cached
        # copy of this page with a stale token fails the CSRF check on submit.
        return HTMLResponse(
            to_xml(
                AuthPage(AuthComponents.render_login_page(next_path=next_path), title="Sign In")
            ),
            headers={"Cache-Control": "no-store"},
        )

    @rt("/login/submit", methods=["POST"])
    @csrf_protected
    @rate_limited_ip(bucket="login", per_ip=10, window_s=60)
    async def login_submit(request: Request) -> FT | HtmlDocument | RedirectResponse:
        """Process login with graph-native auth"""
        try:
            form_data = await request.form()
            # The hidden field is a value the browser sent back: judged again, as it arrived.
            next_path = local_return_path(form_data.get("next"))

            # Validate form data via Pydantic
            try:
                login = LoginRequest(
                    username=safe_form_string(form_data.get("username")),
                    password=SecretStr(safe_form_string(form_data.get("password"))),
                )
            except ValidationError as e:
                error_msg = _first_validation_error(e)
                return AuthPage(
                    AuthComponents.render_login_page(error_message=error_msg, next_path=next_path),
                    title="Sign In",
                )

            # Check if graph_auth service is available
            if not graph_auth:
                return AuthPage(
                    AuthComponents.render_login_page(
                        error_message="Authentication service unavailable", next_path=next_path
                    ),
                    title="Sign In",
                )

            # Determine if input is email or username
            if "@" in login.username:
                email = login.username
            else:
                # Look up email by username from Neo4j — folded as sign-up stored it
                user_result = await user_service.get_user_by_username(fold_username(login.username))
                if user_result.is_error or not user_result.value:
                    return AuthPage(
                        AuthComponents.render_login_page(
                            error_message="Invalid username or password", next_path=next_path
                        ),
                        title="Sign In",
                    )
                email = user_result.value.email

            # Get client info for audit trail
            ip_address = request.client.host if request.client else "unknown"
            user_agent = request.headers.get("user-agent", "unknown")

            # Authenticate with graph-native auth
            auth_result = await graph_auth.sign_in(
                email=email,
                password=login.password.get_secret_value(),
                ip_address=ip_address,
                user_agent=user_agent,
            )

            if auth_result.is_error:
                error = auth_result.expect_error()
                logger.warning(f"Login failed for {email}: {error.message}")
                return AuthPage(
                    AuthComponents.render_login_page(
                        error_message=error.display_message, next_path=next_path
                    ),
                    title="Sign In",
                )

            session_data = auth_result.value
            user = session_data["user"]

            # Clear old session first
            session = getattr(request, "session", None)
            if session is not None:
                session.clear()

            # Set new session with token
            set_current_user(
                request,
                user_uid=session_data["user_uid"],
                session_token=session_data["session_token"],
                is_admin=user.can_manage_users(),
                is_teacher=user.is_teacher(),
            )

            is_admin = user.can_manage_users()
            logger.info(
                f"User logged in: {email} ({session_data['user_uid']}) "
                f"(admin={is_admin}, teacher={user.is_teacher()})"
            )
            return RedirectResponse(next_path or "/today", status_code=303)

        except Exception as e:  # safety-net: HTTP error boundary
            logger.error(f"Login error: {e}", exc_info=True)
            return AuthComponents.render_login_error("Login failed, please try again.")

    # ========================================================================
    # PASSWORD RESET
    # ========================================================================

    @rt("/forgot-password", methods=["GET"])
    def forgot_password_page(
        _request: Request,
    ) -> FT:
        """Show forgot password email form"""
        return AuthComponents.render_forgot_password_form()

    @rt("/forgot-password", methods=["POST"])
    @csrf_protected
    @rate_limited_ip(bucket="forgot-password", per_ip=5, window_s=300)
    async def forgot_password_submit(request: Request) -> FT:
        """Process forgot password request — send reset email"""
        form_data = await request.form()
        email = safe_form_string(form_data.get("email"))

        try:
            forgot = ForgotPasswordRequest(email=email)
        except ValidationError as e:
            error_msg = _first_validation_error(e)
            return AuthComponents.render_forgot_password_form(error_message=error_msg)

        if "@" not in forgot.email:
            return AuthComponents.render_forgot_password_form(
                error_message="Please enter a valid email address"
            )

        await graph_auth.reset_password_email(forgot.email)
        return AuthComponents.render_password_reset_sent(forgot.email)

    # ========================================================================
    # PASSWORD RESET (Token-Based)
    # ========================================================================

    @rt("/reset-password")
    def reset_password_page(request: Request, token: str = "") -> FT | RedirectResponse:
        """Show reset password form where users enter token and new password"""
        # If already logged in, redirect to the landing
        if is_authenticated(request):
            return RedirectResponse("/today", status_code=303)

        return AuthComponents.render_reset_password_page(token=token)

    @rt("/reset-password/submit", methods=["POST"])
    @csrf_protected
    @rate_limited_ip(bucket="reset-password", per_ip=5, window_s=300)
    async def reset_password_submit(request: Request) -> FT:
        """Process password reset with token"""
        try:
            form_data = await request.form()
            token_value = safe_form_string(form_data.get("token"))

            # Validate form data via Pydantic
            try:
                reset = ResetPasswordRequest(
                    token=SecretStr(token_value),
                    password=SecretStr(safe_form_string(form_data.get("password"))),
                    confirm_password=SecretStr(safe_form_string(form_data.get("confirm_password"))),
                )
            except ValidationError as e:
                error_msg = _first_validation_error(e)
                return AuthComponents.render_reset_password_page(
                    error_message=error_msg,
                    token=token_value,
                )

            # Check if graph_auth service is available
            if not graph_auth:
                return AuthComponents.render_reset_password_page(
                    error_message="Authentication service unavailable",
                    token=token_value,
                )

            # Get client info for audit trail
            ip_address = request.client.host if request.client else "unknown"
            user_agent = request.headers.get("user-agent", "unknown")

            # Reset password with token
            result = await graph_auth.reset_password_with_token(
                token_value=reset.token.get_secret_value(),
                new_password=reset.password.get_secret_value(),
                ip_address=ip_address,
                user_agent=user_agent,
            )

            if result.is_error:
                error = result.expect_error()
                return AuthComponents.render_reset_password_page(
                    error_message=error.display_message,
                    token=token_value,
                )

            logger.info("Password reset successfully via token")
            return AuthComponents.render_reset_password_success()

        except Exception as e:  # safety-net: HTTP error boundary
            logger.error(f"Password reset error: {e}")
            return AuthComponents.render_reset_password_page(
                error_message="Password reset failed, please try again."
            )

    # ========================================================================
    # LOGOUT
    # ========================================================================

    @rt("/logout")
    async def logout(request: Request) -> RedirectResponse:
        """Process logout - invalidate session in Neo4j and clear cookie"""
        user_uid = get_current_user(request)
        session = getattr(request, "session", None)
        session_token = session.get("session_token") if session else None

        # Invalidate session in Neo4j if we have graph_auth and session_token
        if graph_auth and session_token:
            ip_address = request.client.host if request.client else "unknown"
            user_agent = request.headers.get("user-agent", "unknown")

            await graph_auth.sign_out(
                session_token=session_token,
                ip_address=ip_address,
                user_agent=user_agent,
            )

        # Clear cookie session
        clear_current_user(request)

        logger.info(f"User logged out: {user_uid}")

        return RedirectResponse("/login", status_code=303)

    # Collect all routes

    logger.info("Auth UI routes registered")


__all__ = ["create_auth_ui_routes"]
