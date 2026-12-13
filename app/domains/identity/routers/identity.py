"""HTTP controller mỏng cho đăng nhập, refresh, đăng xuất và current user."""

from typing import Annotated

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Path,
    Query,
    Request,
    Response,
    status,
)

from app.core.config import Settings, get_settings
from app.domains.identity.exceptions import (
    ManagerUserEmailAlreadyExists,
    RefreshTokenAlreadyExists,
    RoleNameAlreadyExists,
    UserSessionNotFound,
    InvalidCredentials
)
from app.domains.identity.models.manager_user import ManagerUserStatus
from app.domains.identity.routers.dependencies import (
    get_current_identity,
    get_authentication_service,
    get_manager_user_service,
    get_role_service,
    require_access_control_create,
    require_access_control_read,
    require_access_control_update,
    require_user_management_create,
    require_user_management_read,
    require_user_management_update,
)
from app.domains.identity.routers.http import (
    AUTHENTICATION_ERRORS,
    delete_refresh_cookie,
    remaining_seconds,
    raise_unauthorized,
    set_refresh_cookie,
)
from app.domains.identity.schemas.authentication import (
    AccessTokenResponse,
    LoginRequest,
    LoginResponse,
    PermissionGrantRead,
)
from app.domains.identity.schemas.action import ActionRead
from app.domains.identity.schemas.management_function import ManagementFunctionRead
from app.domains.identity.schemas.manager_user import (
    ManagerUserCreate,
    ManagerUserPage,
    ManagerUserRead,
    ManagerUserUpdate,
)
from app.domains.identity.schemas.permission import PermissionRead
from app.domains.identity.schemas.role import (
    RoleCreate,
    RolePermissionsUpdate,
    RoleRead,
    RoleUpdate,
)
from app.domains.identity.services.authentication import (
    AuthenticationService,
    AuthenticatedIdentity,
)
from app.domains.identity.services.manager_user import ManagerUserService
from app.domains.identity.services.role import RoleService


auth_router = APIRouter(prefix="/auth", tags=["Authentication"])
manager_user_router = APIRouter(prefix="/manager-users", tags=["Manager User"])
role_router = APIRouter(prefix="/roles")

UserManagementRead = Annotated[AuthenticatedIdentity, Depends(
    require_user_management_read)]
UserManagementCreate = Annotated[AuthenticatedIdentity, Depends(
    require_user_management_create)]
UserManagementUpdate = Annotated[AuthenticatedIdentity, Depends(
    require_user_management_update)]
AccessControlRead = Annotated[AuthenticatedIdentity, Depends(
    require_access_control_read)]
AccessControlCreate = Annotated[AuthenticatedIdentity, Depends(
    require_access_control_create)]
AccessControlUpdate = Annotated[AuthenticatedIdentity, Depends(
    require_access_control_update)]

# ==============================================================================================================
# Các endpoint thuộc về AuthenticationService.
# ==============================================================================================================


@auth_router.post("/login", response_model=LoginResponse)
def login(
    payload: LoginRequest,
    response: Response,
    service: Annotated[AuthenticationService, Depends(get_authentication_service)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> LoginResponse:
    """Tạo session, trả Access Token và đặt Refresh Token HttpOnly."""

    try:
        result = service.login(
            email=payload.email,
            password=payload.password.get_secret_value(),
        )
    except InvalidCredentials as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    except AUTHENTICATION_ERRORS as exc:
        raise_unauthorized(exc)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    except RefreshTokenAlreadyExists as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Unable to create a unique session",
        ) from exc

    set_refresh_cookie(
        response,
        token=result.refresh_token,
        expires_at=result.user_session.expires_at,
        settings=settings,
    )
    return LoginResponse(
        access_token=result.access_token.token,
        expires_in=remaining_seconds(result.access_token.expires_at),
        user=ManagerUserRead.model_validate(result.manager_user),
    )


@auth_router.post("/refresh", response_model=AccessTokenResponse)
def refresh_access_token(
    request: Request,
    response: Response,
    service: Annotated[AuthenticationService, Depends(get_authentication_service)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> AccessTokenResponse:
    """Xoay Refresh Token cookie và cấp Access Token mới."""

    refresh_token = request.cookies.get(settings.auth_refresh_cookie_name)
    if not refresh_token:
        raise_unauthorized()
    try:
        result = service.refresh(refresh_token)
    except AUTHENTICATION_ERRORS as exc:
        raise_unauthorized(exc)
    except RefreshTokenAlreadyExists as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Unable to rotate refresh token",
        ) from exc

    set_refresh_cookie(
        response,
        token=result.refresh_token,
        expires_at=result.user_session.expires_at,
        settings=settings,
    )
    return AccessTokenResponse(
        access_token=result.access_token.token,
        expires_in=remaining_seconds(result.access_token.expires_at),
    )


@auth_router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(
    request: Request,
    response: Response,
    service: Annotated[AuthenticationService, Depends(get_authentication_service)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> None:
    """Thu hồi session hiện tại và luôn xóa Refresh Token cookie."""

    refresh_token = request.cookies.get(settings.auth_refresh_cookie_name)
    if refresh_token:
        try:
            service.logout(refresh_token)
        except UserSessionNotFound:
            # Logout idempotent: cookie cũ vẫn bị xóa nếu session đã mất.
            pass
    delete_refresh_cookie(response, settings)


@auth_router.get("/me", response_model=ManagerUserRead)
def get_me(identity: Annotated[AuthenticatedIdentity, Depends(get_current_identity)]) -> ManagerUserRead:
    return ManagerUserRead.model_validate(identity.manager_user)


@auth_router.get("/me/permissions", response_model=list[PermissionGrantRead])
def get_my_permissions(
    identity: Annotated[AuthenticatedIdentity, Depends(get_current_identity)],
    service: Annotated[AuthenticationService, Depends(get_authentication_service)],
) -> list[PermissionGrantRead]:
    """Trả quyền của chính tài khoản hiện tại, không yêu cầu quyền quản lý role."""

    return [
        PermissionGrantRead(function_name=function_name, action_name=action_name)
        for function_name, action_name in service.list_permission_grants(
            identity.manager_user.id
        )
    ]

# ==============================================================================================================
# Các endpoint thuộc về ManagerUserService.
# ==============================================================================================================


@manager_user_router.get("", response_model=ManagerUserPage)
def list_manager_users(
    _identity: UserManagementRead,
    service: Annotated[ManagerUserService, Depends(get_manager_user_service)],
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    search: Annotated[str | None, Query(min_length=1, max_length=255)] = None,
    user_status: Annotated[ManagerUserStatus | None, Query()] = None,
) -> ManagerUserPage:
    return service.list_manager_users(
        offset=offset,
        limit=limit,
        search=search,
        user_status=user_status,
    )


@manager_user_router.post("", response_model=ManagerUserRead, status_code=status.HTTP_201_CREATED)
def create_manager_user(
    payload: ManagerUserCreate,
    _identity: UserManagementCreate,
    service: Annotated[ManagerUserService, Depends(get_manager_user_service)],
) -> ManagerUserRead:
    try:
        user = service.create_manager_user(
            role_id=payload.role_id,
            email=payload.email,
            password=payload.password.get_secret_value(),
            full_name=payload.full_name,
            user_status=payload.user_status,
        )
    except ManagerUserEmailAlreadyExists as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return ManagerUserRead.model_validate(user)


@manager_user_router.get("/{user_id}", response_model=ManagerUserRead)
def get_manager_user(
    user_id: Annotated[str, Path(min_length=1, max_length=50)],
    _identity: UserManagementRead,
    service: Annotated[ManagerUserService, Depends(get_manager_user_service)],
) -> ManagerUserRead:
    return ManagerUserRead.model_validate(service.get_manager_user(user_id))


@manager_user_router.patch("/{user_id}", response_model=ManagerUserRead)
def update_manager_user(
    user_id: Annotated[str, Path(min_length=1, max_length=50)],
    payload: ManagerUserUpdate,
    _identity: UserManagementUpdate,
    service: Annotated[ManagerUserService, Depends(get_manager_user_service)],
) -> ManagerUserRead:
    try:
        user = service.update_manager_user(
            user_id,
            role_id=payload.role_id,
            email=payload.email,
            full_name=payload.full_name,
            user_status=payload.user_status,
            password=(
                payload.password.get_secret_value()
                if payload.password is not None
                else None
            ),
        )
    except ManagerUserEmailAlreadyExists as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return ManagerUserRead.model_validate(user)


# ==============================================================================================================
# Các endpoint thuộc về RoleService.
# ==============================================================================================================

@role_router.get("", response_model=list[RoleRead], tags=["Role"])
def list_roles(
    _identity: AccessControlRead,
    service: Annotated[RoleService, Depends(get_role_service)],
    search: Annotated[str | None, Query(min_length=1, max_length=255)] = None,
) -> list[RoleRead]:
    return [
        RoleRead.model_validate(role)
        for role in service.list_roles(search=search)
    ]


@role_router.post(
    "", response_model=RoleRead, status_code=status.HTTP_201_CREATED,
    tags=["Role"],
)
def create_role(
    payload: RoleCreate,
    identity: AccessControlCreate,
    service: Annotated[RoleService, Depends(get_role_service)],
) -> RoleRead:
    try:
        role = service.create_role(
            name=payload.name,
            description=payload.description,
            permission_ids=payload.permission_ids,
            actor_user_id=identity.manager_user.id,
        )
    except RoleNameAlreadyExists as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return RoleRead.model_validate(role)

@role_router.get(
    "/permissions", response_model=list[PermissionRead], tags=["Permission"],
)
def list_permissions(
    _identity: AccessControlRead,
    service: Annotated[RoleService, Depends(get_role_service)],
) -> list[PermissionRead]:
    return [
        PermissionRead.model_validate(permission)
        for permission in service.list_permissions()
    ]


@role_router.get(
    "/actions", response_model=list[ActionRead], tags=["Permission"],
)
def list_actions(
    _identity: AccessControlRead,
    service: Annotated[RoleService, Depends(get_role_service)],
) -> list[ActionRead]:
    """Trả catalog hành động thực tế để dựng các cột của ma trận quyền."""

    return [ActionRead.model_validate(action) for action in service.list_actions()]


@role_router.get(
    "/management-functions",
    response_model=list[ManagementFunctionRead],
    tags=["Permission"],
)
def list_management_functions(
    _identity: AccessControlRead,
    service: Annotated[RoleService, Depends(get_role_service)],
) -> list[ManagementFunctionRead]:
    """Trả catalog chức năng thực tế để dựng các hàng của ma trận quyền."""

    return [
        ManagementFunctionRead.model_validate(function)
        for function in service.list_management_functions()
    ]

@role_router.get("/{role_id}", response_model=RoleRead, tags=["Role"])
def get_role(
    role_id: Annotated[str, Path(min_length=1, max_length=50)],
    _identity: AccessControlRead,
    service: Annotated[RoleService, Depends(get_role_service)],
) -> RoleRead:
    return RoleRead.model_validate(service.get_role(role_id))


@role_router.patch("/{role_id}", response_model=RoleRead, tags=["Role"])
def update_role(
    role_id: Annotated[str, Path(min_length=1, max_length=50)],
    payload: RoleUpdate,
    identity: AccessControlUpdate,
    service: Annotated[RoleService, Depends(get_role_service)],
) -> RoleRead:
    try:
        role = service.update_role(
            role_id,
            actor_user_id=identity.manager_user.id,
            name=payload.name,
            description=payload.description,
            update_description="description" in payload.model_fields_set,
        )
    except RoleNameAlreadyExists as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return RoleRead.model_validate(role)


@role_router.get(
    "/{role_id}/permissions",
    response_model=list[PermissionRead],
    tags=["Role Permission"],
)
def list_role_permissions(
    role_id: Annotated[str, Path(min_length=1, max_length=50)],
    _identity: AccessControlRead,
    service: Annotated[RoleService, Depends(get_role_service)],
) -> list[PermissionRead]:
    return [
        PermissionRead.model_validate(permission)
        for permission in service.list_role_permissions(role_id)
    ]


@role_router.put(
    "/{role_id}/permissions",
    response_model=list[PermissionRead],
    tags=["Role Permission"],
)
def replace_role_permissions(
    role_id: Annotated[str, Path(min_length=1, max_length=50)],
    payload: RolePermissionsUpdate,
    identity: AccessControlUpdate,
    service: Annotated[RoleService, Depends(get_role_service)],
) -> list[PermissionRead]:
    permissions = service.replace_role_permissions(
        role_id,
        permission_ids=payload.permission_ids,
        actor_user_id=identity.manager_user.id,
    )
    return [PermissionRead.model_validate(permission) for permission in permissions]
