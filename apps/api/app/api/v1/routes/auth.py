from fastapi import APIRouter, BackgroundTasks, Request, Response, status

from app.api.deps import AppSettings, CurrentUser, DbSession
from app.core.config import Settings
from app.core.errors import RateLimitedError
from app.core.rate_limit import SlidingWindowRateLimiter
from app.schemas.auth import (
    ForgotPasswordRequest,
    LoginRequest,
    LoginResponse,
    MessageOut,
    RegisterRequest,
    ResetPasswordRequest,
    ResetTokenRequest,
    ResetTokenStatus,
    UserOut,
)
from app.schemas.common import ErrorResponse
from app.services import auth_service, password_reset_service

router = APIRouter(prefix="/auth", tags=["auth"])

_login_limiter: SlidingWindowRateLimiter | None = None
_reset_limiter: SlidingWindowRateLimiter | None = None  # sending reset emails
_reset_use_limiter: SlidingWindowRateLimiter | None = None  # checking/using reset links

RESET_REQUESTED = (
    "If an account exists for that email, we've sent a link to reset its password. "
    "Check your inbox; the link expires soon."
)


def get_login_limiter(settings: Settings) -> SlidingWindowRateLimiter:
    global _login_limiter
    if _login_limiter is None or _login_limiter.limit != settings.login_rate_limit_per_minute:
        _login_limiter = SlidingWindowRateLimiter(settings.login_rate_limit_per_minute, 60)
    return _login_limiter


def get_reset_limiter(settings: Settings) -> SlidingWindowRateLimiter:
    global _reset_limiter
    if _reset_limiter is None or _reset_limiter.limit != settings.password_reset_rate_limit:
        _reset_limiter = SlidingWindowRateLimiter(settings.password_reset_rate_limit, 15 * 60)
    return _reset_limiter


def get_reset_use_limiter(settings: Settings) -> SlidingWindowRateLimiter:
    """Looser: one honest reset takes a check plus one or more submits."""
    global _reset_use_limiter
    limit = settings.password_reset_rate_limit * 4
    if _reset_use_limiter is None or _reset_use_limiter.limit != limit:
        _reset_use_limiter = SlidingWindowRateLimiter(limit, 15 * 60)
    return _reset_use_limiter


def _check_reset_rate(request: Request, limiter: SlidingWindowRateLimiter, *keys: str) -> None:
    client_ip = request.client.host if request.client else "unknown"
    for key in (f"ip:{client_ip}", *keys):
        if not limiter.hit(key):
            raise RateLimitedError("Too many password reset attempts. Try again in a few minutes.")


def _set_session_cookie(response: Response, settings: Settings, token: str, max_age: int) -> None:
    response.set_cookie(
        key=settings.session_cookie_name,
        value=token,
        max_age=max_age,
        httponly=True,
        secure=settings.session_cookie_secure,
        samesite="lax",
        path="/",
    )


@router.post(
    "/register",
    response_model=UserOut,
    status_code=status.HTTP_201_CREATED,
    responses={403: {"model": ErrorResponse}, 409: {"model": ErrorResponse}},
    summary="Create a local account and start a session",
)
def register(
    data: RegisterRequest, response: Response, db: DbSession, settings: AppSettings
) -> UserOut:
    user = auth_service.register(db, settings, data)
    token, _ = auth_service.issue_token(settings, user)
    _set_session_cookie(response, settings, token, settings.access_token_ttl_minutes * 60)
    return UserOut.model_validate(user)


@router.post(
    "/login",
    response_model=LoginResponse,
    responses={401: {"model": ErrorResponse}, 429: {"model": ErrorResponse}},
    summary="Sign in with email and password",
)
def login(
    data: LoginRequest, request: Request, response: Response, db: DbSession, settings: AppSettings
) -> LoginResponse:
    client_ip = request.client.host if request.client else "unknown"
    key = f"{client_ip}:{auth_service.normalize_email(data.email)}"
    if not get_login_limiter(settings).hit(key):
        raise RateLimitedError("Too many sign-in attempts. Wait a minute and try again.")
    user = auth_service.authenticate(db, settings, data)
    token, expires_at = auth_service.issue_token(settings, user)
    _set_session_cookie(response, settings, token, settings.access_token_ttl_minutes * 60)
    return LoginResponse(
        user=UserOut.model_validate(user), access_token=token, expires_at=expires_at
    )


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT, summary="End the session")
def logout(settings: AppSettings) -> Response:
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    response.delete_cookie(settings.session_cookie_name, path="/", samesite="lax", httponly=True)
    return response


@router.get(
    "/me",
    response_model=UserOut,
    responses={401: {"model": ErrorResponse}},
    summary="Current user",
)
def me(user: CurrentUser) -> UserOut:
    return UserOut.model_validate(user)


# --- password reset -------------------------------------------------------------------


@router.post(
    "/forgot-password",
    response_model=MessageOut,
    status_code=status.HTTP_202_ACCEPTED,
    responses={429: {"model": ErrorResponse}},
    summary="Email a password reset link (same answer whether or not the account exists)",
)
def forgot_password(
    data: ForgotPasswordRequest,
    request: Request,
    background: BackgroundTasks,
    settings: AppSettings,
) -> MessageOut:
    email = auth_service.normalize_email(data.email)
    _check_reset_rate(request, get_reset_limiter(settings), f"email:{email}")
    # The lookup, token and email happen after the response, so neither the answer nor
    # its timing reveals whether the account exists.
    background.add_task(password_reset_service.process_reset_request, settings, email)
    return MessageOut(message=RESET_REQUESTED)


@router.post(
    "/reset-password/validate",
    response_model=ResetTokenStatus,
    responses={429: {"model": ErrorResponse}},
    summary="Check that a reset link is still usable (does not use it up)",
)
def validate_reset_token(
    data: ResetTokenRequest, request: Request, db: DbSession, settings: AppSettings
) -> ResetTokenStatus:
    _check_reset_rate(request, get_reset_use_limiter(settings))
    return ResetTokenStatus(valid=password_reset_service.token_is_valid(db, data.token))


@router.post(
    "/reset-password",
    response_model=MessageOut,
    responses={400: {"model": ErrorResponse}, 429: {"model": ErrorResponse}},
    summary="Set a new password with a reset link (signs out all sessions)",
)
def reset_password(
    data: ResetPasswordRequest, request: Request, db: DbSession, settings: AppSettings
) -> MessageOut:
    _check_reset_rate(request, get_reset_use_limiter(settings))
    password_reset_service.reset_password(db, settings, data.token, data.new_password)
    return MessageOut(message="Your password has been changed. Sign in with your new password.")
