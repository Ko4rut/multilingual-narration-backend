from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.domains.identity.exceptions import (
    InactiveManagerUser,
    InvalidAccessToken,
    InvalidCredentials,
    ManagerUserNotFound,
    RefreshTokenAlreadyExists,
    UserSessionExpired,
    UserSessionNotFound,
    UserSessionRevoked,
)
from app.domains.identity.models.manager_user import (
    ManagerUserModel,
    ManagerUserStatus,
)
from app.domains.identity.models.user_session import UserSessionModel
from app.domains.identity.repositories.manager_user import ManagerUserRepository
from app.domains.identity.repositories.permission import PermissionRepository
from app.domains.identity.repositories.user_session import UserSessionRepository
from app.domains.identity.security import (
    AccessTokenClaims,
    Argon2PasswordHasher,
    IssuedAccessToken,
    JwtAccessTokenSigner,
    SecureRefreshTokenManager,
)
from app.domains.identity.utils.identity import (
    generate_dated_identifier,
    normalize_email,
    required_text,
    utc_now,
)


ACTIVE_USER_STATUS = ManagerUserStatus.ACTIVE


@dataclass(frozen=True, slots=True)
class CredentialLoginResult:
    """Kết quả đăng nhập; Refresh Token thô chỉ được gửi qua cookie."""

    manager_user: ManagerUserModel
    user_session: UserSessionModel
    access_token: IssuedAccessToken
    refresh_token: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class RefreshResult:
    """Kết quả xoay Refresh Token và cấp Access Token mới."""

    user_session: UserSessionModel
    access_token: IssuedAccessToken
    refresh_token: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class AuthenticatedIdentity:
    """Tài khoản và claim đã được xác minh từ một Bearer Access Token."""

    manager_user: ManagerUserModel
    user_session: UserSessionModel
    claims: AccessTokenClaims


class AuthenticationService:
    """Điều phối đăng nhập, vòng đời phiên và kiểm tra quyền RBAC."""

    def __init__(
        self,
        session: Session,
        manager_user_repository: ManagerUserRepository,
        user_session_repository: UserSessionRepository,
        permission_repository: PermissionRepository,
        password_hasher: Argon2PasswordHasher,
        access_token_signer: JwtAccessTokenSigner,
        refresh_token_manager: SecureRefreshTokenManager,
        *,
        refresh_token_ttl: timedelta = timedelta(days=30),
        clock: Callable[[], datetime] = utc_now,
        id_factory: Callable[[str, datetime], str] = generate_dated_identifier,
    ):
        if refresh_token_ttl <= timedelta(0):
            raise ValueError("refresh_token_ttl must be positive")
        self.session = session
        self.manager_user_repository = manager_user_repository
        self.user_session_repository = user_session_repository
        self.permission_repository = permission_repository
        self.password_hasher = password_hasher
        self.access_token_signer = access_token_signer
        self.refresh_token_manager = refresh_token_manager
        self.refresh_token_ttl = refresh_token_ttl
        self.clock = clock
        self.id_factory = id_factory

    def authenticate_credentials(
        self, *, email: str, password: str
    ) -> ManagerUserModel:
        """Validate credentials without creating or mutating a session."""

        manager_user = self.manager_user_repository.get_by_email(
            normalize_email(email)
        )
        is_valid_password = self.password_hasher.verify_password(
            password,
            manager_user.password_hash if manager_user is not None else None,
        )
        if manager_user is None or not is_valid_password:
            raise InvalidCredentials("Invalid email or password")
        if manager_user.user_status != ACTIVE_USER_STATUS:
            raise InactiveManagerUser("Manager user is inactive")
        return manager_user

    def login(self, *, email: str, password: str) -> CredentialLoginResult:
        """Xác minh credential, tạo session rồi cấp cặp token."""

        created_at = self.clock()
        try:
            with self.session.begin():
                # Login owns the transaction, including credential lookup and
                # session persistence. Do not commit from authenticate_credentials.
                manager_user = self.authenticate_credentials(
                    email=email, password=password
                )

                issued_refresh_token = self.refresh_token_manager.issue_refresh_token()
                user_session = UserSessionModel(
                    id=self.id_factory("sess", created_at),             
                    user_id=manager_user.id,                            
                    refresh_token_hash=issued_refresh_token.token_hash, 
                    expires_at=created_at + self.refresh_token_ttl,     
                    created_at=created_at,                             
                    revoked_at=None,                                                         
                )

                manager_user.last_login_at = created_at
                self.user_session_repository.add(user_session)
                self.session.flush()
                access_token = self.access_token_signer.issue_access_token(
                    user_id=manager_user.id,
                    session_id=user_session.id,
                    role_id=manager_user.role_id,
                )

        except IntegrityError as exc:
            self._translate_session_integrity_error(exc)

        return CredentialLoginResult(
            manager_user=manager_user,                  # manager_user: để router lấy thông tin (email, full_name, ...)
            user_session=user_session,                  # user_session: để router biết expires_at (tính expires_in)
            access_token=access_token,                  # access_token: trả trong body response
            refresh_token=issued_refresh_token.token,   # refresh_token: token THÔ, router sẽ set vào cookie HttpOnly
        )

    def authenticate_access_token(self, token: str) -> AuthenticatedIdentity:
        """Xác minh JWT và đối chiếu lại tài khoản hiện tại trong database."""

        claims = self.access_token_signer.decode_access_token(token)
        user_session = self.user_session_repository.get_by_id(claims.session_id)
        if user_session is None or user_session.user_id != claims.user_id:
            raise UserSessionNotFound("User session not found")
        self._require_usable_session(user_session, self.clock())
        manager_user = self._require_manager_user(claims.user_id)
        if manager_user.user_status != ACTIVE_USER_STATUS:
            raise InactiveManagerUser("Manager user is inactive")
        if manager_user.role_id != claims.role_id:
            # Token mang role cũ không được tiếp tục sử dụng sau khi đổi role.
            raise InvalidAccessToken("Access token role is no longer current")
        return AuthenticatedIdentity(
            manager_user=manager_user,
            user_session=user_session,
            claims=claims,
        )

    def refresh(self, refresh_token: str) -> RefreshResult:
        """Khóa session, xoay Refresh Token và cấp Access Token mới."""

        token_hash = self.refresh_token_manager.hash_refresh_token(refresh_token)
        now = self.clock()
        try:
            with self.session.begin():
                user_session = (self.user_session_repository.get_by_refresh_token_hash_for_update(token_hash))
                if user_session is None:
                    raise UserSessionNotFound("User session not found")
                self._require_usable_session(user_session, now)
                manager_user = self._require_manager_user(user_session.user_id)
                if manager_user.user_status != ACTIVE_USER_STATUS:
                    raise InactiveManagerUser("Manager user is inactive")

                issued_refresh_token = (
                    self.refresh_token_manager.issue_refresh_token()
                )
                user_session.refresh_token_hash = issued_refresh_token.token_hash
                self.session.flush()
                access_token = self.access_token_signer.issue_access_token(
                    user_id=manager_user.id,
                    session_id=user_session.id,
                    role_id=manager_user.role_id,
                )
        except IntegrityError as exc:
            self._translate_session_integrity_error(exc)

        return RefreshResult(
            user_session=user_session,
            access_token=access_token,
            refresh_token=issued_refresh_token.token,
        )

    def logout(self, refresh_token: str) -> UserSessionModel:
        """Thu hồi đúng session sở hữu Refresh Token được gửi lên."""

        token_hash = self.refresh_token_manager.hash_refresh_token(refresh_token)
        revoked_at = self.clock()
        with self.session.begin():
            user_session = (
                self.user_session_repository.get_by_refresh_token_hash_for_update(
                    token_hash
                )
            )
            if user_session is None:
                raise UserSessionNotFound("User session not found")
            if user_session.revoked_at is None:
                user_session.revoked_at = revoked_at
                self.session.flush()
        return user_session

    def has_permission(self, user_id: str, *, function_name: str, action_name: str,) -> bool:
        """Kiểm tra vai trò của người dùng có một quyền chức năng/hành động."""

        manager_user = self._require_manager_user(user_id)
        if manager_user.user_status != ACTIVE_USER_STATUS:
            return False
        return self.permission_repository.role_has_permission(
            manager_user.role_id,
            function_name=required_text(function_name, "function_name"),
            action_name=required_text(action_name, "action_name"),
        )

    def list_permission_grants(self, user_id: str) -> list[tuple[str, str]]:
        """Lấy các quyền hiệu lực của tài khoản để client điều chỉnh giao diện."""

        manager_user = self._require_manager_user(user_id)
        if manager_user.user_status != ACTIVE_USER_STATUS:
            raise InactiveManagerUser("Manager user is inactive")
        return self.permission_repository.get_grants_by_role_id(manager_user.role_id)

    def _require_manager_user(self, user_id: str) -> ManagerUserModel:
        manager_user = self.manager_user_repository.get_by_id(user_id)
        if manager_user is None:
            raise ManagerUserNotFound("Manager user not found")
        return manager_user

    @staticmethod
    def _require_usable_session(
        user_session: UserSessionModel,
        now: datetime,
    ) -> None:
        if user_session.revoked_at is not None:
            raise UserSessionRevoked("User session has been revoked")
        if user_session.expires_at <= now:
            raise UserSessionExpired("User session has expired")

    @staticmethod
    def _constraint_name(exc: IntegrityError) -> str | None:
        diagnostic = getattr(exc.orig, "diag", None)
        return getattr(diagnostic, "constraint_name", None)

    def _translate_session_integrity_error(self, exc: IntegrityError) -> None:
        if self._constraint_name(exc) == "user_session_refresh_token_hash_key":
            raise RefreshTokenAlreadyExists(
                "Refresh-token hash already exists"
            ) from exc
        raise exc

