"""Full-stack Language admin harness executed in an isolated subprocess."""

from __future__ import annotations

import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from secrets import token_hex, token_urlsafe
from threading import Barrier
from unittest.mock import patch

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from sqlalchemy import create_engine, delete, select
from sqlalchemy.orm import Session


database_url = os.environ["TEST_DATABASE_URL"]
os.environ["DATABASE_URL"] = database_url

private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
os.environ["JWT_PRIVATE_KEY"] = private_key.private_bytes(
    serialization.Encoding.PEM,
    serialization.PrivateFormat.PKCS8,
    serialization.NoEncryption(),
).decode()
public_key = private_key.public_key().public_bytes(
    serialization.Encoding.PEM,
    serialization.PublicFormat.SubjectPublicKeyInfo,
).decode()
os.environ["JWT_PUBLIC_KEYS"] = json.dumps({"language-test": public_key})
os.environ["JWT_ACTIVE_KEY_ID"] = "language-test"
os.environ["AUTH_COOKIE_SECURE"] = "false"

from fastapi.testclient import TestClient

from app.domains.catalog.models import Language
from app.domains.catalog.repositories.language import LanguageRepository
from app.domains.catalog.schemas import LanguageRead
from app.domains.identity.models.action import ActionModel
from app.domains.identity.models.management_function import ManagementFunctionModel
from app.domains.identity.models.manager_user import ManagerUserModel, ManagerUserStatus
from app.domains.identity.models.permission import PermissionModel
from app.domains.identity.models.role import RoleModel
from app.domains.identity.models.role_permission import RolePermissionModel
from app.domains.identity.security import Argon2PasswordHasher
from app.main import create_app


ACTIONS = ("read", "create", "update")
TEST_LANGUAGE_CODES = ("zza", "aar", "abk", "ace")


def run() -> None:
    suffix = token_hex(4)
    function_id = f"func-{suffix}"
    owns_function = False
    role_id = f"role-{suffix}"
    user_id = f"user-{suffix}"
    permission_ids = {
        action: f"perm-{action[0]}{suffix}" for action in ACTIONS
    }
    poi_update_permission_id = f"perm-poi-{suffix}"
    owned_poi_function_id: str | None = None
    email = f"language-{suffix}@test.invalid"
    password = token_urlsafe(24)
    language_id: str | None = None
    alternate_language_id: str | None = None
    alternate_language_name = f"Disabled Language {suffix}"
    test_language_codes: list[str] = []
    race_names = (f"Zaza Full Stack {suffix}", f"Zaza Concurrent {suffix}")
    engine = create_engine(database_url, pool_pre_ping=True)

    def grant(action_name: str) -> None:
        with Session(engine) as session, session.begin():
            session.add(
                RolePermissionModel(
                    role_id=role_id,
                    permission_id=permission_ids[action_name],
                )
            )

    try:
        now = datetime.now(timezone.utc)
        with Session(engine) as session, session.begin():
            existing_function = session.scalar(
                select(ManagementFunctionModel.id).where(
                    ManagementFunctionModel.name == "Language Management"
                )
            )
            if existing_function is not None:
                function_id = existing_function
            else:
                owns_function = True

            existing_codes = set(
                session.scalars(
                    select(Language.language_code).where(
                        Language.language_code.in_(TEST_LANGUAGE_CODES)
                    )
                )
            )
            test_language_codes = [
                code for code in TEST_LANGUAGE_CODES if code not in existing_codes
            ][:2]
            if len(test_language_codes) != 2:
                raise RuntimeError("isolated database needs two free Language test codes")
            test_language_code, alternate_language_code = test_language_codes

            actions = {
                action.name: action
                for action in session.scalars(
                    select(ActionModel).where(ActionModel.name.in_(ACTIONS))
                )
            }
            if set(actions) != set(ACTIONS):
                raise RuntimeError("isolated database lacks standard RBAC actions")

            if owns_function:
                session.add(
                    ManagementFunctionModel(
                        id=function_id,
                        name="Language Management",
                        description="Temporary Language full-stack test function",
                    )
                )
            session.add(
                RoleModel(
                    id=role_id,
                    name=f"Language Test Role {suffix}",
                    description="Temporary Language full-stack test role",
                    created_by=None,
                    last_updated_by=None,
                    created_at=now,
                    last_updated_at=now,
                )
            )
            session.flush()
            session.add(
                ManagerUserModel(
                    id=user_id,
                    role_id=role_id,
                    email=email,
                    password_hash=Argon2PasswordHasher().hash_password(password),
                    full_name="Language Full Stack Test",
                    user_status=ManagerUserStatus.ACTIVE,
                    created_at=now,
                    last_updated_at=now,
                    last_login_at=None,
                )
            )
            for action_name, permission_id in permission_ids.items():
                session.add(
                    PermissionModel(
                        id=permission_id,
                        function_id=function_id,
                        action_id=actions[action_name].id,
                    )
                )

            poi_function_id = session.scalar(
                select(ManagementFunctionModel.id).where(
                    ManagementFunctionModel.name == "POI Management"
                )
            )
            if poi_function_id is None:
                owned_poi_function_id = poi_function_id = f"func-poi-{suffix}"
                session.add(
                    ManagementFunctionModel(
                        id=poi_function_id,
                        name="POI Management",
                        description="Temporary POI function for Language permission isolation",
                    )
                )
                session.flush()
            session.add(
                PermissionModel(
                    id=poi_update_permission_id,
                    function_id=poi_function_id,
                    action_id=actions["update"].id,
                )
            )
            session.flush()
            session.add(
                RolePermissionModel(role_id=role_id, permission_id=poi_update_permission_id)
            )

        with TestClient(create_app()) as client:
            unauthorized = client.get("/api/v1/admin/catalog/languages")
            assert unauthorized.status_code == 401
            print("admin_without_token=401")

            login = client.post(
                "/api/v1/auth/login",
                json={"email": email, "password": password},
            )
            assert login.status_code == 200
            assert login.json()["user"]["id"] == user_id
            print("login=200")
            headers = {
                "Authorization": f"Bearer {login.json()['access_token']}"
            }

            read_denied = client.get(
                "/api/v1/admin/catalog/languages", headers=headers
            )
            assert read_denied.status_code == 403
            grant("read")
            read_allowed = client.get(
                "/api/v1/admin/catalog/languages", headers=headers
            )
            assert read_allowed.status_code == 200
            assert [row["id"] for row in read_allowed.json()] == sorted(
                row["id"] for row in read_allowed.json()
            )
            print("read=403_then_200")

            payload = {
                "language_code": test_language_code,
                "language_name": race_names[0],
                "language_status": "SUPPORTED",
            }
            create_denied = client.post(
                "/api/v1/admin/catalog/languages",
                headers=headers,
                json=payload,
            )
            assert create_denied.status_code == 403
            grant("create")

            barrier = Barrier(2)
            get_conflict = LanguageRepository.get_conflict

            def check_before_write(repository, **criteria):
                conflict = get_conflict(repository, **criteria)
                # Let both transactions reach the write after checking for a conflict.
                barrier.wait(timeout=10)
                assert conflict is None
                return conflict

            def create_with_name(name):
                return client.post(
                    "/api/v1/admin/catalog/languages",
                    headers=headers,
                    json={**payload, "language_name": name},
                )

            with patch.object(LanguageRepository, "get_conflict", check_before_write):
                with ThreadPoolExecutor(max_workers=2) as executor:
                    created = list(executor.map(create_with_name, race_names))

            assert sorted(response.status_code for response in created) == [201, 409]
            success = next(response for response in created if response.status_code == 201)
            language_id = success.json()["id"]
            with Session(engine) as session:
                stored_ids = list(session.scalars(
                    select(Language.id).where(Language.language_code == test_language_code)
                ))
            assert stored_ids == [language_id]
            print("concurrent_create=201_and_409_one_row")

            duplicate = client.post(
                "/api/v1/admin/catalog/languages",
                headers=headers,
                json={
                    "language_code": f"  {test_language_code.upper()}  ",
                    "language_name": f"Duplicate Full Stack {suffix}",
                    "language_status": "SUPPORTED",
                },
            )
            assert duplicate.status_code == 409

            duplicate_name = client.post(
                "/api/v1/admin/catalog/languages",
                headers=headers,
                json={
                    **payload,
                    "language_code": alternate_language_code,
                    "language_name": success.json()["language_name"],
                },
            )
            assert duplicate_name.status_code == 409
            with Session(engine) as session:
                stored_ids = list(session.scalars(
                    select(Language.id).where(Language.language_code.in_(test_language_codes))
                ))
            assert stored_ids == [language_id]
            print("duplicate_name=409_one_row")

            public_supported = client.get("/api/v1/catalog/languages")
            assert public_supported.status_code == 200
            assert any(
                row["id"] == language_id for row in public_supported.json()
            )
            print("create=403_then_201")

            alternate_created = client.post(
                "/api/v1/admin/catalog/languages",
                headers=headers,
                json={
                    "language_code": alternate_language_code,
                    "language_name": alternate_language_name,
                    "language_status": "UNSUPPORTED",
                },
            )
            assert alternate_created.status_code == 201
            alternate_language = alternate_created.json()
            assert alternate_language["language_code"] == alternate_language_code
            assert alternate_language["language_name"] == alternate_language_name
            alternate_language_id = alternate_language["id"]
            assert alternate_language["language_status"] == "UNSUPPORTED"
            admin_languages = client.get("/api/v1/admin/catalog/languages", headers=headers)
            assert admin_languages.status_code == 200
            assert alternate_language in admin_languages.json()
            public_languages = client.get("/api/v1/catalog/languages")
            assert public_languages.status_code == 200
            assert all(row["id"] != alternate_language_id for row in public_languages.json())
            print("create_unsupported=201_admin_only")

            grants = client.get("/api/v1/auth/me/permissions", headers=headers)
            assert grants.status_code == 200
            assert {"function_name": "POI Management", "action_name": "update"} in grants.json()
            assert {"function_name": "Language Management", "action_name": "update"} not in grants.json()

            update_denied = client.patch(
                f"/api/v1/admin/catalog/languages/{language_id}",
                headers=headers,
                json={
                    "language_name": f"Zaza Full Stack Updated {suffix}",
                    "language_status": "UNSUPPORTED",
                },
            )
            assert update_denied.status_code == 403
            print("poi_update_grant_cannot_update_language=403")
            grant("update")
            update_allowed = client.patch(
                f"/api/v1/admin/catalog/languages/{language_id}",
                headers=headers,
                json={
                    "language_name": f"Zaza Full Stack Updated {suffix}",
                    "language_status": "UNSUPPORTED",
                },
            )
            assert update_allowed.status_code == 200
            assert update_allowed.json()["language_status"] == "UNSUPPORTED"
            public_unsupported = client.get("/api/v1/catalog/languages")
            assert public_unsupported.status_code == 200
            assert all(
                row["id"] != language_id for row in public_unsupported.json()
            )
            admin_unsupported = client.get("/api/v1/admin/catalog/languages", headers=headers)
            assert admin_unsupported.status_code == 200
            assert update_allowed.json() in admin_unsupported.json()
            print("update=403_then_200")

            reenabled = client.patch(
                f"/api/v1/admin/catalog/languages/{language_id}",
                headers=headers,
                json={"language_status": "SUPPORTED"},
            )
            assert reenabled.status_code == 200
            expected_language = {
                **update_allowed.json(),
                "language_status": "SUPPORTED",
            }
            assert reenabled.json() == expected_language

            public_reenabled = client.get("/api/v1/catalog/languages")
            assert public_reenabled.status_code == 200
            assert expected_language in public_reenabled.json()
            print("reenable=200_returns_to_public_list")

            new_name = f"Renamed Language {suffix}"
            renamed = client.patch(
                f"/api/v1/admin/catalog/languages/{language_id}",
                headers=headers,
                json={"language_name": f" {new_name} "},
            )
            assert renamed.status_code == 200
            renamed_language = {**expected_language, "language_name": new_name}
            assert renamed.json() == renamed_language
            with Session(engine) as session:
                stored = LanguageRead.model_validate(session.get(Language, language_id))
            assert stored.model_dump(mode="json") == renamed_language
            print("rename_only=200_preserves_code_and_status")

            blank_name = client.patch(
                f"/api/v1/admin/catalog/languages/{language_id}",
                headers=headers,
                json={"language_name": "  \t ", "language_status": "UNSUPPORTED"},
            )
            assert blank_name.status_code == 422
            with Session(engine) as session:
                stored = LanguageRead.model_validate(session.get(Language, language_id))
            assert stored.model_dump(mode="json") == renamed_language
            print("blank_rename=422_language_unchanged")

            shared_name = f"Concurrent Rename {suffix}"
            attempts = [(renamed_language, "UNSUPPORTED"), (alternate_language, "SUPPORTED")]

            def rename_to_shared_name(attempt):
                before, new_status = attempt
                return client.patch(
                    f"/api/v1/admin/catalog/languages/{before['id']}",
                    headers=headers,
                    json={"language_name": shared_name, "language_status": new_status},
                )

            with patch.object(LanguageRepository, "get_conflict", check_before_write):
                with ThreadPoolExecutor(max_workers=2) as executor:
                    renamed_results = list(executor.map(rename_to_shared_name, attempts))

            assert sorted(response.status_code for response in renamed_results) == [200, 409]
            with Session(engine) as session:
                for (before, new_status), response in zip(attempts, renamed_results, strict=True):
                    expected = before
                    if response.status_code == 200:
                        expected = {
                            **before,
                            "language_name": shared_name,
                            "language_status": new_status,
                        }
                        assert response.json() == expected
                    stored = LanguageRead.model_validate(session.get(Language, before["id"]))
                    assert stored.model_dump(mode="json") == expected
            print("concurrent_rename=200_and_409_loser_unchanged")

            for row in (renamed_language, alternate_language):
                enabled = client.patch(
                    f"/api/v1/admin/catalog/languages/{row['id']}",
                    headers=headers,
                    json={"language_status": "SUPPORTED"},
                )
                assert enabled.status_code == 200

            public_list = client.get("/api/v1/catalog/languages")
            admin_list = client.get("/api/v1/admin/catalog/languages", headers=headers)
            for response in (public_list, admin_list):
                assert response.status_code == 200
                ids = [row["id"] for row in response.json()]
                assert {language_id, alternate_language_id}.issubset(ids)
                assert ids == sorted(ids)
            print("list_languages=multiple_rows_ordered_by_id")

            delete_not_supported = client.delete(
                f"/api/v1/admin/catalog/languages/{language_id}",
                headers=headers,
            )
            assert delete_not_supported.status_code == 405
            print("delete=405")
    finally:
        with Session(engine) as session, session.begin():
            language_ids = [
                value for value in (language_id, alternate_language_id) if value is not None
            ]
            if language_ids:
                session.execute(delete(Language).where(Language.id.in_(language_ids)))
            if test_language_codes:
                # Clean up test-specific rows even when a create assertion fails.
                session.execute(delete(Language).where(
                    Language.language_code.in_(test_language_codes),
                    Language.language_name.in_((*race_names, alternate_language_name)),
                ))
            session.execute(
                delete(RolePermissionModel).where(
                    RolePermissionModel.role_id == role_id
                )
            )
            session.execute(
                delete(ManagerUserModel).where(ManagerUserModel.id == user_id)
            )
            session.execute(
                delete(PermissionModel).where(
                    PermissionModel.id.in_((*permission_ids.values(), poi_update_permission_id))
                )
            )
            session.execute(delete(RoleModel).where(RoleModel.id == role_id))
            if owns_function:
                session.execute(
                    delete(ManagementFunctionModel).where(
                        ManagementFunctionModel.id == function_id
                    )
                )
            if owned_poi_function_id is not None:
                session.execute(
                    delete(ManagementFunctionModel).where(
                        ManagementFunctionModel.id == owned_poi_function_id
                    )
                )
        with Session(engine) as session:
            assert session.get(ManagerUserModel, user_id) is None
            assert session.get(RoleModel, role_id) is None
            if owns_function:
                assert session.get(ManagementFunctionModel, function_id) is None
            else:
                assert session.get(ManagementFunctionModel, function_id) is not None
            assert all(
                session.get(PermissionModel, permission_id) is None
                for permission_id in (*permission_ids.values(), poi_update_permission_id)
            )
            if owned_poi_function_id is not None:
                assert session.get(ManagementFunctionModel, owned_poi_function_id) is None
            assert all(session.get(Language, value) is None for value in language_ids)
        print("cleanup=ok")
        engine.dispose()


if __name__ == "__main__":
    run()
