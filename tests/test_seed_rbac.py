"""Verify the Listening Analytics permission seeded for new admin roles."""

from types import SimpleNamespace

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.models import (
    Action, ManagementFunction, ManagerUser, Permission, Role, RolePermission,
)
from app.core.database import Base
from app.domains.identity.repositories.permission import PermissionRepository
from scripts.seed import seed_identity


def test_seed_assigns_listening_analytics_read_only_when_admin_role_is_new(
    monkeypatch,
):
    # Avoid expensive password hashing in this isolated RBAC seed test.
    monkeypatch.setattr(
        "scripts.seed.Argon2PasswordHasher",
        lambda: SimpleNamespace(hash_password=lambda password: "test-hash"),
    )
    engine = create_engine("sqlite+pysqlite:///:memory:")
    models = (Action, ManagementFunction, Role, Permission, RolePermission, ManagerUser)
    Base.metadata.create_all(engine, tables=[model.__table__ for model in models])

    with Session(engine) as session, session.begin():
        seed_identity(session)
        role = session.scalar(select(Role).where(Role.name == "Super Administrator"))
        assert role is not None
        permissions = PermissionRepository(session)
        assert permissions.role_has_permission(
            role.id, function_name="Listening Analytics", action_name="read"
        )
        assert permissions.role_has_permission(
            role.id, function_name="Access Control", action_name="read"
        )
        assert permissions.role_has_permission(
            role.id, function_name="Access Control", action_name="create"
        )
        assert permissions.role_has_permission(
            role.id, function_name="Access Control", action_name="update"
        )

        # Re-seeding must not restore permissions an administrator revoked.
        listening_function = session.scalar(
            select(ManagementFunction).where(
                ManagementFunction.name == "Listening Analytics"
            )
        )
        read_action = session.scalar(select(Action).where(Action.name == "read"))
        permission = session.scalar(
            select(Permission).where(
                Permission.function_id == listening_function.id,
                Permission.action_id == read_action.id,
            )
        )
        link = session.get(
            RolePermission, (permission.id, role.id),
        )
        assert link is not None
        session.delete(link)
        session.flush()

        seed_identity(session)
        assert not permissions.role_has_permission(
            role.id, function_name="Listening Analytics", action_name="read"
        )


def test_seed_creates_limited_content_editor_role_and_account(monkeypatch):
    monkeypatch.setattr(
        "scripts.seed.Argon2PasswordHasher",
        lambda: SimpleNamespace(hash_password=lambda password: f"hash:{password}"),
    )
    engine = create_engine("sqlite+pysqlite:///:memory:")
    models = (Action, ManagementFunction, Role, Permission, RolePermission, ManagerUser)
    Base.metadata.create_all(engine, tables=[model.__table__ for model in models])

    with Session(engine) as session, session.begin():
        users = seed_identity(session)
        editor = users["editor@mnr.com"]
        role = session.scalar(select(Role).where(Role.id == editor.role_id))
        permissions = PermissionRepository(session)

        assert role is not None
        assert role.name == "Content Editor"
        assert editor.password_hash == "hash:editor123"
        assert permissions.role_has_permission(
            role.id, function_name="POI Management", action_name="update"
        )
        assert permissions.role_has_permission(
            role.id,
            function_name="Narration Content Management",
            action_name="read",
        )
        assert permissions.role_has_permission(
            role.id, function_name="Listening Analytics", action_name="read"
        )
        assert permissions.role_has_permission(
            role.id, function_name="Language Management", action_name="read"
        )
        assert not permissions.role_has_permission(
            role.id,
            function_name="Narration Content Management",
            action_name="publish",
        )
        assert not permissions.role_has_permission(
            role.id, function_name="User Management", action_name="read"
        )
        assert not permissions.role_has_permission(
            role.id, function_name="Offline Package Management", action_name="read"
        )
        assert not permissions.role_has_permission(
            role.id, function_name="Access Control", action_name="read"
        )

        session.flush()
        seed_identity(session)
        assert session.scalars(
            select(ManagerUser).where(ManagerUser.email == "editor@mnr.com")
        ).all() == [editor]
