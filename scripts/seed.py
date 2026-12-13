from __future__ import annotations

import argparse
import os
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
from typing import Any

from sqlalchemy import Enum as SqlEnum, delete, inspect, select, text
from sqlalchemy.orm import Session

from app.db import session_scope
from app.core.config import get_settings
from app.domains.catalog.models.language import LanguageStatus
from app.domains.identity.security.argon2_password_hasher import Argon2PasswordHasher
from app.domains.poi.providers.qr_code import create_poi_qr_payload
from app.models import (
    Action,
    ContentAudio,
    Language,
    ManagementFunction,
    ManagerUser,
    OfflinePackage,
    Permission,
    PoiCategory,
    PoiCategoryMapping,
    PoiContent,
    PointOfInterest,
    Region,
    Role,
    RolePermission,
)


SEED_TIME = datetime(2026, 9, 1, 8, 0, tzinfo=timezone.utc)
# Development bootstrap only. Override through SEED_ADMIN_PASSWORD outside local dev.
DEFAULT_DEV_ADMIN_PASSWORD = "admin123"
DEFAULT_DEV_EDITOR_PASSWORD = "editor123"

STRING_ID_PREFIXES = {
    Action: "acts",
    Language: "lang",
    ManagementFunction: "func",
    Permission: "perm",
    PoiCategory: "cat",
    Region: "region",
    Role: "role",
}
DATED_ID_PREFIXES = {
    ContentAudio: "audio",
    ManagerUser: "user",
    PoiContent: "cont",
    PointOfInterest: "poi",
}

ACTIVE_DEMO_AUDIO = {
    "nam-hai-church": {
        "checksum": "4f2205e2cfd6646801a1a8beefce0415a8b4d72f40a855a99311455f85be2c98",
        "size": 148_608,
        "duration_sec": 19,
    },
    "saigon-university-main-campus": {
        "checksum": "431c1d8c046a4d4f3d78552b2deb665586d398b9cbdb4e3d060fec3181a23397",
        "size": 161_856,
        "duration_sec": 21,
    },
    "thien-lam-pagoda": {
        "checksum": "8a846b0932c7587453acbfcc9165827b2f0d7232d95146a0c27ae2ee4563fc85",
        "size": 122_880,
        "duration_sec": 16,
    },
    "an-phu-pagoda": {
        "checksum": "ecbd91a745c66536e79f6538f154fa970589078a55cfd927796164e091a1cefe",
        "size": 147_264,
        "duration_sec": 19,
    },
    "vo-van-kiet-park": {
        "checksum": "a81b4f78a7d7b4d61b325b64bd51706982c5d035ce8f2b52030ab95d05dc0fae",
        "size": 157_440,
        "duration_sec": 20,
    },
    "chanh-hung-park": {
        "checksum": "659305fa305e020c846c34557e13faa4b1a470ecc506aff7f030627b87bfc789",
        "size": 131_328,
        "duration_sec": 17,
    },
}


def digest(value: str) -> str:
    return sha256(value.encode("utf-8")).hexdigest()


def stable_suffix(model: type[Any], lookup: dict[str, Any], length: int = 8) -> str:
    natural_key = "|".join(
        f"{key}={lookup[key]}" for key in sorted(lookup)
    )
    return digest(f"{model.__tablename__}:{natural_key}")[:length]


def seed_id(
    model: type[Any],
    lookup: dict[str, Any],
    values: dict[str, Any],
) -> str:
    suffix = stable_suffix(model, lookup)
    if model in STRING_ID_PREFIXES:
        return f"{STRING_ID_PREFIXES[model]}-{suffix}"

    created_at = values.get("created_at", SEED_TIME)
    date_part = created_at.strftime("%d%m%y")
    if model in DATED_ID_PREFIXES:
        return f"{DATED_ID_PREFIXES[model]}-{date_part}-{suffix}"
    raise ValueError(f"No seed ID strategy for {model.__name__}")


def get_or_create(
    session: Session,
    model: type[Any],
    lookup: dict[str, Any],
    values: dict[str, Any] | None = None,
):
    instance = session.scalar(select(model).filter_by(**lookup))
    if instance is None:
        create_values = dict(values or {})
        if hasattr(model, "id") and "id" not in lookup and "id" not in create_values:
            create_values["id"] = seed_id(model, lookup, create_values)
        instance = model(**lookup, **create_values)
        session.add(instance)
        session.flush()
    return instance


def seed_identity(session: Session):
    actions = {
        name: get_or_create(session, Action, {"name": name})
        for name in ("create", "read", "update", "delete", "approve", "publish")
    }
    access_control_function_is_new = session.scalar(
        select(ManagementFunction).filter_by(name="Access Control")
    ) is None
    function_specs = [
        ("POI Management", "Manage points of interest and their metadata."),
        (
            "Narration Content Management",
            "Manage multilingual narration content and generated audio.",
        ),
        ("User Management", "Manage administrator accounts and access."),
        (
            "Offline Package Management",
            "Build and publish downloadable offline content packages.",
        ),
        ("Listening Analytics", "Review listening activity and analytics."),
        ("Language Management", "Manage the supported language catalog."),
        ("Access Control", "Manage roles and their permission assignments."),
    ]
    functions = {
        name: get_or_create(
            session, ManagementFunction, {"name": name}, {"description": description}
        )
        for name, description in function_specs
    }

    # Grant everything only when the role is first created. Re-seeding must
    # not undo permissions changed later through the administration UI.
    role_name = "Super Administrator"
    role = session.scalar(select(Role).filter_by(name=role_name))
    role_is_new = role is None
    if role_is_new:
        role = get_or_create(
            session,
            Role,
            {"name": role_name},
            {
                "description": "Full administrative access.",
                "created_at": SEED_TIME,
                "last_updated_at": SEED_TIME,
            },
        )

    permission_matrix = {
        "POI Management": ["create", "read", "update", "delete"],
        "Narration Content Management": [
            "create", "read", "update", "approve", "publish",
        ],
        "User Management": ["create", "read", "update", "delete"],
        "Offline Package Management": [
            "create", "read", "update", "delete", "publish",
        ],
        "Listening Analytics": ["read"],
        "Language Management": ["read", "create", "update"],
        "Access Control": ["read", "create", "update"],
    }
    permissions = {}
    for function_name, action_names in permission_matrix.items():
        for action_name in action_names:
            permissions[(function_name, action_name)] = get_or_create(
                session,
                Permission,
                {
                    "function_id": functions[function_name].id,
                    "action_id": actions[action_name].id,
                },
            )

    if role_is_new:
        for permission in permissions.values():
            get_or_create(
                session,
                RolePermission,
                {"role_id": role.id, "permission_id": permission.id},
            )
    elif access_control_function_is_new:
        # Existing databases need the newly introduced role-management grants
        # once. Later seeds must not restore grants revoked by an administrator.
        for action_name in permission_matrix["Access Control"]:
            permission = permissions[("Access Control", action_name)]
            get_or_create(
                session,
                RolePermission,
                {"role_id": role.id, "permission_id": permission.id},
            )

    admin_email = "admin@mnr.com"
    admin = session.scalar(select(ManagerUser).filter_by(email=admin_email))
    if admin is None:
        # Hash with the same Argon2id helper used by the manager-user API.
        # The seed never stores plaintext or resets an existing admin password.
        password_hash = Argon2PasswordHasher().hash_password(
            os.environ.get("SEED_ADMIN_PASSWORD", DEFAULT_DEV_ADMIN_PASSWORD)
        )
        admin = get_or_create(
            session,
            ManagerUser,
            {"email": admin_email},
            {
                "role_id": role.id,
                "password_hash": password_hash,
                "full_name": "Quản trị hệ thống",
                "user_status": "ACTIVE",
                "created_at": SEED_TIME,
                "last_updated_at": SEED_TIME,
                "last_login_at": None,
            },
        )

    if role_is_new:
        role.created_by = admin.id
        role.last_updated_by = admin.id

    editor_role_name = "Content Editor"
    editor_role = session.scalar(select(Role).filter_by(name=editor_role_name))
    editor_role_is_new = editor_role is None
    if editor_role_is_new:
        editor_role = get_or_create(
            session,
            Role,
            {"name": editor_role_name},
            {
                "description": (
                    "Create and update POIs and narration content without "
                    "publishing or access-management privileges."
                ),
                "created_by": admin.id,
                "last_updated_by": admin.id,
                "created_at": SEED_TIME,
                "last_updated_at": SEED_TIME,
            },
        )

    editor_permission_specs = {
        "POI Management": ("create", "read", "update"),
        "Narration Content Management": ("create", "read", "update"),
        "Listening Analytics": ("read",),
        "Language Management": ("read",),
    }
    if editor_role_is_new:
        for function_name, action_names in editor_permission_specs.items():
            for action_name in action_names:
                permission = permissions[(function_name, action_name)]
                get_or_create(
                    session,
                    RolePermission,
                    {
                        "role_id": editor_role.id,
                        "permission_id": permission.id,
                    },
                )

    editor_email = "editor@mnr.com"
    editor = session.scalar(select(ManagerUser).filter_by(email=editor_email))
    if editor is None:
        editor_password_hash = Argon2PasswordHasher().hash_password(
            os.environ.get(
                "SEED_CONTENT_EDITOR_PASSWORD",
                DEFAULT_DEV_EDITOR_PASSWORD,
            )
        )
        editor = get_or_create(
            session,
            ManagerUser,
            {"email": editor_email},
            {
                "role_id": editor_role.id,
                "password_hash": editor_password_hash,
                "full_name": "Biên tập nội dung",
                "user_status": "ACTIVE",
                "created_at": SEED_TIME,
                "last_updated_at": SEED_TIME,
                "last_login_at": None,
            },
        )

    return {admin_email: admin, editor_email: editor}


def reconcile_legacy_language_statuses(session: Session) -> int:
    """Explicit, pre-0005 migration repair for legacy language VARCHAR statuses.

    Only known values are mapped: active/supported -> SUPPORTED and
    unsupported -> UNSUPPORTED (case and surrounding whitespace ignored).
    Unknown statuses are rejected rather than guessed. This uses Core SQL
    because ORM Enum loading rejects old values such as 'active'.
    Run via --reconcile-language-statuses BEFORE Alembic upgrade.
    """
    # Compose runs this before Alembic even on a completely empty volume.
    # A missing table is expected until migration 0001 has created it.
    inspector = inspect(session.connection())
    if not inspector.has_table("language"):
        return 0

    # Migrations >=0005 already use the PostgreSQL enum. No legacy VARCHAR
    # status can remain there; skip SQL designed for the pre-0005 schema.
    status_column = next(
        column for column in inspector.get_columns("language")
        if column["name"] == "language_status"
    )
    if isinstance(status_column["type"], SqlEnum):
        return 0

    statuses = session.execute(
        text("SELECT DISTINCT language_status FROM language")
    ).scalars().all()
    allowed = {"active", "supported", "unsupported"}
    unknown = [
        value for value in statuses
        if value is None or value.strip().lower() not in allowed
    ]
    if unknown:
        raise ValueError(
            "Unknown language_status values: "
            + ", ".join(repr(value) for value in unknown)
            + ". Review these rows before retrying."
        )
    result = session.execute(
        text(
            """
            UPDATE language
            SET language_status = CASE
                WHEN lower(trim(language_status)) IN ('active', 'supported')
                    THEN 'SUPPORTED'
                ELSE 'UNSUPPORTED'
            END
            WHERE language_status <> CASE
                WHEN lower(trim(language_status)) IN ('active', 'supported')
                    THEN 'SUPPORTED'
                ELSE 'UNSUPPORTED'
            END
            """
        )
    )
    return result.rowcount


def seed_catalog(session: Session):
    # Use the canonical LanguageStatus enum; avoid legacy "active" statuses.
    # Existing supported/unsupported values are intentionally not overwritten:
    # an administrator may have disabled a language after the initial seed.
    language_specs = [
        ("vi", "Tiếng Việt", LanguageStatus.SUPPORTED),
        ("en", "English", LanguageStatus.SUPPORTED),
        ("ja", "日本語", LanguageStatus.SUPPORTED),
        ("fr", "Français", LanguageStatus.SUPPORTED),
        ("ko", "한국어", LanguageStatus.SUPPORTED),
    ]
    languages = {
        code: get_or_create(
            session,
            Language,
            {"language_code": code},
            {"language_name": name, "language_status": status},
        )
        for code, name, status in language_specs
    }

    region_specs = [
        ("district-1", "District 1"),
        ("district-3", "District 3"),
        ("district-4", "District 4"),
        ("district-5", "District 5"),
        ("district-6", "District 6"),
        ("district-7", "District 7"),
        ("district-8", "District 8"),
        ("district-10", "District 10"),
        ("district-11", "District 11"),
        ("district-12", "District 12"),
        ("binh-tan-district", "Binh Tan District"),
        ("binh-thanh-district", "Binh Thanh District"),
        ("go-vap-district", "Go Vap District"),
        ("phu-nhuan-district", "Phu Nhuan District"),
        ("tan-binh-district", "Tan Binh District"),
        ("tan-phu-district", "Tan Phu District"),
    ]
    regions = {}
    for code, name in region_specs:
        region = get_or_create(
            session,
            Region,
            {"region_code": code},
            {"region_name": name},
        )
        # Catalog seed labels are canonical English demo data.
        region.region_name = name
        regions[code] = region

    category_specs = [
        ("HISTORICAL", "Historical Site"),
        ("MUSEUM", "Museum"),
        ("MARKET", "Market"),
        ("ARCHITECTURE", "Architecture"),
        ("CULTURAL", "Cultural Site"),
        ("RELIGIOUS", "Religious Site"),
        ("EDUCATIONAL", "Educational Institution"),
        ("PARK", "Park"),
    ]
    categories = {}
    for code, name in category_specs:
        category = get_or_create(
            session,
            PoiCategory,
            {"category_code": code},
            {"category_name": name},
        )
        # Existing records may have been renamed through Admin. Do not undo it.
        categories[code] = category
    return languages, regions, categories


def seed_pois(session: Session, users, regions, categories):
    admin = users["admin@mnr.com"]
    image_base_url = get_settings().poi_image_public_base_url.rstrip("/")
    poi_specs = [
        (
            "ben-thanh-market",
            "Ben Thanh Market",
            "district-1",
            "Le Loi Street, Ben Thanh Ward, District 1, Ho Chi Minh City",
            "10.772461",
            "106.698055",
            "60.00",
            ["MARKET", "CULTURAL"],
            "8b44c8c70e5656f16af3f293b5c9c3e6818261958cc697ec25e21cceebcd3121.jpg",
        ),
        (
            "saigon-central-post-office",
            "Saigon Central Post Office",
            "district-1",
            "2 Cong Xa Paris Square, Ben Nghe Ward, District 1, Ho Chi Minh City",
            "10.779725",
            "106.699939",
            "50.00",
            ["ARCHITECTURE", "HISTORICAL"],
            "fdd96e601f5817e677df800b3057219dc1b8639d08a138bb966413ced1e92c3b.jpg",
        ),
        (
            "war-remnants-museum",
            "War Remnants Museum",
            "district-3",
            "28 Vo Van Tan Street, Vo Thi Sau Ward, District 3, Ho Chi Minh City",
            "10.779796",
            "106.692243",
            "75.00",
            ["MUSEUM", "HISTORICAL"],
            "c3f5f7632a5412accbbe0c1a220d710d1731712bc35021d6caaedcdecea6257c.jpg",
        ),
        (
            "reunification-palace",
            "Reunification Palace",
            "district-1",
            "135 Nam Ky Khoi Nghia Street, Ben Thanh Ward, District 1, Ho Chi Minh City",
            "10.777028",
            "106.695400",
            "70.00",
            ["HISTORICAL", "ARCHITECTURE", "CULTURAL"],
            "7bb4a76742d6d4445ce9c7cfb456ea4c020f5ca80d57537569f2e27c5fb68e3a.jpg",
        ),
        (
            "notre-dame-cathedral-saigon",
            "Notre-Dame Cathedral Basilica of Saigon",
            "district-1",
            "1 Cong Xa Paris Square, Ben Nghe Ward, District 1, Ho Chi Minh City",
            "10.779783",
            "106.699018",
            "50.00",
            ["RELIGIOUS", "ARCHITECTURE", "HISTORICAL"],
            "bf3ad61b5f9c697e6f605a65c660ab69162b2fcdd8c83e0c5eceb62611fd8a25.jpg",
        ),
        (
            "ho-chi-minh-city-museum",
            "Ho Chi Minh City Museum",
            "district-1",
            "65 Ly Tu Trong Street, Ben Nghe Ward, District 1, Ho Chi Minh City",
            "10.775987",
            "106.699615",
            "50.00",
            ["MUSEUM", "HISTORICAL", "ARCHITECTURE"],
            "9f321cf6e6e90e6de99441f5c5f741af5ce3ce28475b5a1ace9a2bd7fa39f9bb.jpg",
        ),
        (
            "jade-emperor-pagoda",
            "Jade Emperor Pagoda",
            "district-1",
            "73 Mai Thi Luu Street, Da Kao Ward, District 1, Ho Chi Minh City",
            "10.791737",
            "106.697968",
            "45.00",
            ["RELIGIOUS", "CULTURAL", "HISTORICAL"],
            "5bb667c59ba7ed034cf52f5850fe80f0538ca5aff1589512e935e0734810cf5a.jpg",
        ),
        (
            "saigon-opera-house",
            "Saigon Opera House",
            "district-1",
            "7 Lam Son Square, Ben Nghe Ward, District 1, Ho Chi Minh City",
            "10.776229",
            "106.703011",
            "45.00",
            ["ARCHITECTURE", "CULTURAL", "HISTORICAL"],
            "62a5b5a5b0bca7e4e77cf4e6e67cba42531be9be8e8e524058e44f5af7ed9c0c.jpg",
        ),
        (
            "nha-rong-wharf",
            "Nha Rong Wharf",
            "district-4",
            "1 Nguyen Tat Thanh Street, Ward 12, District 4, Ho Chi Minh City",
            "10.768154",
            "106.706514",
            "60.00",
            ["MUSEUM", "HISTORICAL"],
            "4561d3cf3625edd76ff2f75b377017a2d1b2be2fa182778be061b76e2e09de0f.jpg",
        ),
        (
            "landmark-81",
            "Landmark 81",
            "binh-thanh-district",
            "720A Dien Bien Phu Street, Ward 22, Binh Thanh District, Ho Chi Minh City",
            "10.794790",
            "106.721148",
            "80.00",
            ["ARCHITECTURE", "CULTURAL"],
            "81a94ee490c7ee443277bb637da5960a76027df10ad8dcd49953a35490ddd0c4.png",
        ),
        (
            "giac-lam-pagoda",
            "Giac Lam Pagoda",
            "tan-binh-district",
            "565 Lac Long Quan Street, Ward 10, Tan Binh District, Ho Chi Minh City",
            "10.779444",
            "106.649167",
            "55.00",
            ["RELIGIOUS", "HISTORICAL", "CULTURAL"],
            "347c54d424e5a8e5c2ca5970044e66949851111982f1e753e0bf432ac3b157f6.jpg",
        ),
        (
            "binh-tay-market",
            "Binh Tay Market",
            "district-6",
            "57A Thap Muoi Street, Ward 2, District 6, Ho Chi Minh City",
            "10.749444",
            "106.651497",
            "65.00",
            ["MARKET", "CULTURAL", "ARCHITECTURE"],
            "95883ce621f6a69b92b9ceb00c99e0e38d63e1c94c3495e23ad4b71758ef2014.jpg",
        ),
        (
            "nam-hai-church",
            "Nam Hai Church",
            "district-8",
            "277 Pham Hung Street, Ward 4, District 8, Ho Chi Minh City",
            "10.737322",
            "106.671756",
            "50.00",
            ["RELIGIOUS", "CULTURAL"],
            "f538018da81782f0591956bb007a9de865aa122b2de370c2817f25757190ed62.jpg",
        ),
        (
            "saigon-university-main-campus",
            "Saigon University - Main Campus",
            "district-5",
            "273 An Duong Vuong Street, Ward 3, District 5, Ho Chi Minh City",
            "10.759719",
            "106.682284",
            "65.00",
            ["EDUCATIONAL", "HISTORICAL", "ARCHITECTURE"],
            "60905e8c080427b9e30e8b5351cdd7ae0392bb7fcf8ec8aa2f21e9c04e519f7b.jpg",
        ),
        (
            "saigon-university-campus-1",
            "Saigon University - Campus 1",
            "district-3",
            "105 Ba Huyen Thanh Quan Street, Ward 7, District 3, Ho Chi Minh City",
            "10.779150",
            "106.684130",
            "50.00",
            ["EDUCATIONAL"],
            "c3f26ae36e3614640991c8a07eca29f72e4d4e99a1e5b6c3fb54f8657f33140a.jpg",
        ),
        (
            "saigon-university-campus-2",
            "Saigon University - Campus 2",
            "district-1",
            "4 Ton Duc Thang Street, Ben Nghe Ward, District 1, Ho Chi Minh City",
            "10.782428",
            "106.705750",
            "50.00",
            ["EDUCATIONAL"],
            "b9e8a0d353a3142cd0f736d1cc9bdab387e2c5b6169262fb8a4eac089b1cbf86.jpg",
        ),
        (
            "thien-lam-pagoda",
            "Thien Lam Pagoda",
            "district-8",
            "306 Pham Hung Street, Ward 5, District 8, Ho Chi Minh City",
            "10.740130",
            "106.668910",
            "50.00",
            ["RELIGIOUS", "CULTURAL"],
            "e211162d0acc4025d5bd3680045698bf1aa940760565dc15b8929c38ca78bdf5.jpg",
        ),
        (
            "an-phu-pagoda",
            "An Phu Pagoda",
            "district-8",
            "24 Chanh Hung Street, Ward 10, District 8, Ho Chi Minh City",
            "10.742048",
            "106.668894",
            "50.00",
            ["RELIGIOUS", "CULTURAL", "ARCHITECTURE", "HISTORICAL"],
            "9a2a2b9169b7980fd4f93b9049e8724f5fb76ed9144c1fda61496cf20edf2730.jpg",
        ),
        (
            "vo-van-kiet-park",
            "Vo Van Kiet Park",
            "district-5",
            "1022 Vo Van Kiet Street, Ward 5, District 5, Ho Chi Minh City",
            "10.750732",
            "106.668793",
            "70.00",
            ["PARK", "CULTURAL"],
            "d7737c01db68004a1fcccb52b082f9d6a5d69a47f0059707abf072f3d01c63da.jpg",
        ),
        (
            "chanh-hung-park",
            "Chanh Hung Park",
            "district-8",
            "Chanh Hung Ward, District 8, Ho Chi Minh City",
            "10.735270",
            "106.669050",
            "70.00",
            ["PARK", "CULTURAL"],
            "c1288fa039d8a71b7e9a3910527550bacd3a8d4ca419df95906a29e3b581ec67.jpg",
        ),
    ]

    pois = {}
    for (
        code, name, region_code, location, latitude, longitude, radius,
        category_codes, image_filename,
    ) in poi_specs:
        poi_id = seed_id(
            PointOfInterest,
            {"seed_key": code},
            {"created_at": SEED_TIME},
        )
        image_checksum = image_filename.split(".", 1)[0]
        poi = get_or_create(
            session,
            PointOfInterest,
            {"id": poi_id},
            {
                "region_id": regions[region_code].id,
                "poi_image_url": f"{image_base_url}/{image_filename}",
                "image_checksum_sha256": image_checksum,
                "poi_qr_code": create_poi_qr_payload(poi_id),
                "poi_name": name,
                "poi_location": location,
                "poi_status": "INACTIVE",
                "latitude": Decimal(latitude),
                "longitude": Decimal(longitude),
                "trigger_radius_meter": Decimal(radius),
                "created_by": admin.id,
                "last_updated_by": admin.id,
                "created_at": SEED_TIME,
                "last_updated_at": SEED_TIME,
            },
        )
        poi.region_id = regions[region_code].id
        poi.poi_image_url = f"{image_base_url}/{image_filename}"
        poi.image_checksum_sha256 = image_checksum
        poi.poi_qr_code = create_poi_qr_payload(poi.id)
        poi.poi_name = name
        poi.poi_location = location
        poi.poi_status = "INACTIVE"
        poi.latitude = Decimal(latitude)
        poi.longitude = Decimal(longitude)
        poi.trigger_radius_meter = Decimal(radius)
        poi.last_updated_by = admin.id
        poi.last_updated_at = SEED_TIME
        session.execute(
            delete(PoiCategoryMapping).where(PoiCategoryMapping.poi_id == poi.id)
        )
        session.flush()
        pois[code] = poi
        for category_code in category_codes:
            get_or_create(
                session,
                PoiCategoryMapping,
                {
                    "poi_id": poi.id,
                    "poi_category_id": categories[category_code].id,
                },
            )
    return pois


def seed_content(session: Session, users, languages, pois):
    admin = users["admin@mnr.com"]
    audio_base_url = get_settings().tts_audio_public_base_url.rstrip("/")
    content_specs = {
        "ben-thanh-market": {
            "en": (
                "Welcome to Ben Thanh Market",
                "Ben Thanh Market is one of Ho Chi Minh City's best-known landmarks. "
                "Opened in 1914, it remains a lively destination for local food, "
                "handicrafts, textiles, and everyday commerce.",
            ),
            "vi": (
                "Chào mừng đến Chợ Bến Thành",
                "Chợ Bến Thành là một trong những biểu tượng nổi tiếng của Thành phố "
                "Hồ Chí Minh. Hoạt động từ năm 1914, chợ là điểm đến sôi động với ẩm "
                "thực địa phương, hàng thủ công, vải vóc và nhiều mặt hàng thiết yếu.",
            ),
            "ja": (
                "ベンタイン市場へようこそ",
                "ベンタイン市場はホーチミン市を代表する名所の一つです。1914年に開業し、"
                "地元の料理や工芸品、織物、日用品が並ぶ活気ある市場として親しまれています。",
            ),
            "fr": (
                "Bienvenue au marché Ben Thanh",
                "Le marché Ben Thanh est l'un des monuments les plus connus de Hô Chi "
                "Minh-Ville. Ouvert en 1914, il reste un lieu animé pour la cuisine "
                "locale, l'artisanat, les textiles et le commerce quotidien.",
            ),
            "ko": (
                "벤탄 시장에 오신 것을 환영합니다",
                "벤탄 시장은 호찌민시를 대표하는 명소 중 하나입니다. 1914년에 문을 연 뒤 "
                "현지 음식과 수공예품, 직물, 생활용품을 만날 수 있는 활기찬 시장으로 사랑받고 있습니다.",
            ),
        },
        "saigon-central-post-office": {
            "en": (
                "Discover Saigon Central Post Office",
                "Saigon Central Post Office was built between 1886 and 1891. Its "
                "arched hall, iron structure, historic maps, and yellow facade make "
                "it a distinctive landmark that still operates as a post office.",
            ),
            "vi": (
                "Khám phá Bưu điện Trung tâm Sài Gòn",
                "Bưu điện Trung tâm Sài Gòn được xây dựng từ năm 1886 đến 1891. Mái "
                "vòm, kết cấu sắt, các bản đồ cổ và mặt tiền màu vàng tạo nên một công "
                "trình đặc trưng vẫn đang phục vụ người dân đến ngày nay.",
            ),
            "ja": (
                "サイゴン中央郵便局を訪ねて",
                "サイゴン中央郵便局は1886年から1891年にかけて建設されました。アーチ状の"
                "ホール、鉄骨構造、歴史的な地図、黄色い外壁が特徴で、現在も郵便局として営業しています。",
            ),
            "fr": (
                "Découvrez la Poste centrale de Saïgon",
                "La Poste centrale de Saïgon a été construite entre 1886 et 1891. Sa "
                "halle voûtée, sa structure métallique, ses cartes anciennes et sa "
                "façade jaune en font un monument qui fonctionne toujours comme poste.",
            ),
            "ko": (
                "사이공 중앙우체국 둘러보기",
                "사이공 중앙우체국은 1886년부터 1891년 사이에 건축되었습니다. 아치형 홀과 "
                "철골 구조, 옛 지도, 노란 외관이 특징이며 지금도 우체국으로 운영되고 있습니다.",
            ),
        },
        "war-remnants-museum": {
            "en": (
                "Visit the War Remnants Museum",
                "The War Remnants Museum presents photographs, documents, military "
                "equipment, and personal accounts related to the wars in Vietnam. It "
                "invites visitors to reflect on the human impact of war and peace.",
            ),
            "vi": (
                "Tham quan Bảo tàng Chứng tích Chiến tranh",
                "Bảo tàng Chứng tích Chiến tranh trưng bày hình ảnh, tài liệu, phương "
                "tiện quân sự và những câu chuyện cá nhân liên quan đến các cuộc chiến "
                "tại Việt Nam, giúp khách tham quan suy ngẫm về chiến tranh và hòa bình.",
            ),
            "ja": (
                "戦争証跡博物館を訪ねて",
                "戦争証跡博物館では、ベトナムでの戦争に関する写真、資料、軍用装備、"
                "個人の証言を展示し、戦争が人々に与えた影響と平和について考える機会を提供しています。",
            ),
            "fr": (
                "Visitez le musée des Vestiges de la guerre",
                "Le musée présente des photographies, des documents, du matériel "
                "militaire et des témoignages liés aux guerres au Vietnam. Il invite "
                "les visiteurs à réfléchir aux conséquences humaines de la guerre.",
            ),
            "ko": (
                "전쟁박물관 방문",
                "전쟁박물관은 베트남 전쟁과 관련된 사진, 문서, 군사 장비와 개인의 증언을 "
                "전시하며 전쟁이 사람들에게 남긴 영향과 평화의 의미를 생각하게 합니다.",
            ),
        },
        "reunification-palace": {
            "en": (
                "Explore Reunification Palace",
                "Reunification Palace is a landmark of modern Vietnamese history. "
                "Designed by architect Ngo Viet Thu, the building preserves formal "
                "reception rooms, command facilities, and spaces connected with the "
                "events of April 30, 1975.",
            ),
        },
        "notre-dame-cathedral-saigon": {
            "en": (
                "Discover Notre-Dame Cathedral Basilica of Saigon",
                "The cathedral was constructed in the late nineteenth century with "
                "materials imported from France. Its red-brick facade and twin bell "
                "towers form one of the best-known architectural landmarks in central "
                "Ho Chi Minh City.",
            ),
        },
        "ho-chi-minh-city-museum": {
            "en": (
                "Visit Ho Chi Minh City Museum",
                "Housed in the former Gia Long Palace, Ho Chi Minh City Museum "
                "introduces the city's geography, culture, trade, and history. The "
                "neoclassical building is itself an important part of the visit.",
            ),
        },
        "jade-emperor-pagoda": {
            "en": (
                "Visit the Jade Emperor Pagoda",
                "The Jade Emperor Pagoda is known for its richly carved wooden "
                "interiors, statues, incense-filled halls, and blend of Taoist and "
                "Buddhist traditions. It remains an active place of worship.",
            ),
        },
        "saigon-opera-house": {
            "en": (
                "Discover Saigon Opera House",
                "Opened in 1897, Saigon Opera House is a prominent example of French "
                "colonial architecture. Its ornate facade and restored auditorium "
                "continue to host theatre, music, and cultural performances.",
            ),
        },
        "nha-rong-wharf": {
            "en": (
                "Visit Nha Rong Wharf",
                "Nha Rong Wharf stands beside the Saigon River and now houses a "
                "branch of the Ho Chi Minh Museum. The site is associated with Nguyen "
                "Tat Thanh's departure from Vietnam in 1911.",
            ),
        },
        "landmark-81": {
            "en": (
                "Discover Landmark 81",
                "Landmark 81 is a defining feature of Ho Chi Minh City's contemporary "
                "skyline. The mixed-use tower rises above the Saigon River waterfront "
                "and represents the city's rapid urban development.",
            ),
        },
        "giac-lam-pagoda": {
            "en": (
                "Visit Giac Lam Pagoda",
                "Founded in 1744, Giac Lam Pagoda is among the oldest Buddhist temples "
                "in Ho Chi Minh City. Its historic halls, statues, gardens, and stupas "
                "reflect generations of religious and cultural life.",
            ),
        },
        "binh-tay-market": {
            "en": (
                "Explore Binh Tay Market",
                "Binh Tay Market is a major commercial center in Cho Lon. Its central "
                "courtyard, clock tower, and busy wholesale stalls show the enduring "
                "role of trade in the city's Chinese-Vietnamese community.",
            ),
        },
        "nam-hai-church": {
            "vi": (
                "Khám phá Nhà thờ Nam Hải",
                "Nhà thờ Nam Hải tọa lạc tại số 277 đường Phạm Hùng, gần khu vực "
                "Tạ Quang Bửu của Quận 8. Giáo xứ được hình thành từ cộng đồng Công "
                "giáo địa phương và nhận lễ Đức Mẹ Hồn Xác Lên Trời làm bổn mạng.",
            ),
            "en": (
                "Discover Nam Hai Church",
                "Nam Hai Church stands at 277 Pham Hung Street, near the Ta Quang "
                "Buu area of District 8. The parish grew from the local Catholic "
                "community and celebrates the Assumption of Mary as its patronal feast.",
            ),
            "ja": (
                "ナムハイ教会を訪ねて",
                "ナムハイ教会は8区のタ・クアン・ブウ通りに近いファム・フン通り277番地にあります。"
                "地域のカトリック共同体とともに発展し、聖母被昇天を守護の祝日としています。",
            ),
            "ko": (
                "남하이 성당 둘러보기",
                "남하이 성당은 8군 따꽝브우 거리 인근 팜훙 거리 277번지에 있습니다. "
                "지역 가톨릭 공동체와 함께 성장했으며 성모 승천 대축일을 본당 축일로 기념합니다.",
            ),
        },
        "saigon-university-main-campus": {
            "vi": (
                "Tham quan cơ sở chính Đại học Sài Gòn",
                "Cơ sở chính Đại học Sài Gòn nằm tại số 273 An Dương Vương, Quận 5. "
                "Khuôn viên nổi bật với các dãy nhà có giá trị kiến trúc và lịch sử, "
                "đồng thời là trung tâm đào tạo và quản lý chính của nhà trường.",
            ),
            "en": (
                "Visit Saigon University Main Campus",
                "Saigon University's main campus is located at 273 An Duong Vuong "
                "Street in District 5. Its architecturally and historically notable "
                "buildings form the university's principal academic and administrative hub.",
            ),
            "ja": (
                "サイゴン大学本部キャンパスを訪ねて",
                "サイゴン大学の本部キャンパスは5区アン・ズオン・ヴオン通り273番地にあります。"
                "建築的・歴史的価値を持つ校舎が並び、大学の教育と運営の中心となっています。",
            ),
            "ko": (
                "사이공대학교 본교 캠퍼스 방문",
                "사이공대학교 본교는 5군 안즈엉브엉 거리 273번지에 있습니다. "
                "건축적·역사적 가치가 있는 교사들이 자리하며 대학 교육과 행정의 중심 역할을 합니다.",
            ),
        },
        "saigon-university-campus-1": {
            "vi": (
                "Khám phá Cơ sở 1 Đại học Sài Gòn",
                "Cơ sở 1 Đại học Sài Gòn nằm tại số 105 Bà Huyện Thanh Quan, Quận 3. "
                "Đây là một trong các địa điểm giảng dạy của trường, phục vụ học tập, "
                "nghiên cứu và các hoạt động học thuật của sinh viên.",
            ),
            "en": (
                "Discover Saigon University Campus 1",
                "Saigon University Campus 1 is located at 105 Ba Huyen Thanh Quan "
                "Street in District 3. It is one of the university's teaching sites, "
                "supporting student learning, research, and academic activities.",
            ),
            "ja": (
                "サイゴン大学第1キャンパスを訪ねて",
                "サイゴン大学第1キャンパスは3区バー・フエン・タイン・クアン通り105番地にあります。"
                "学生の学習、研究、学術活動を支える大学の教育拠点の一つです。",
            ),
            "ko": (
                "사이공대학교 제1캠퍼스 둘러보기",
                "사이공대학교 제1캠퍼스는 3군 바후옌타인꽌 거리 105번지에 있습니다. "
                "학생의 학습과 연구, 다양한 학술 활동을 지원하는 교육 시설입니다.",
            ),
        },
        "saigon-university-campus-2": {
            "vi": (
                "Khám phá Cơ sở 2 Đại học Sài Gòn",
                "Cơ sở 2 Đại học Sài Gòn nằm tại số 4 Tôn Đức Thắng, Quận 1, gần bờ "
                "sông Sài Gòn. Cơ sở phục vụ các chương trình đào tạo và cung cấp "
                "không gian học tập cho giảng viên, sinh viên của trường.",
            ),
            "en": (
                "Discover Saigon University Campus 2",
                "Saigon University Campus 2 is located at 4 Ton Duc Thang Street in "
                "District 1, near the Saigon River. The campus supports academic "
                "programs and provides learning spaces for university staff and students.",
            ),
            "ja": (
                "サイゴン大学第2キャンパスを訪ねて",
                "サイゴン大学第2キャンパスはサイゴン川に近い1区トン・ドゥック・タン通り4番地にあります。"
                "教育課程を支え、教職員と学生に学習の場を提供しています。",
            ),
            "ko": (
                "사이공대학교 제2캠퍼스 둘러보기",
                "사이공대학교 제2캠퍼스는 사이공강 인근 1군 똔득탕 거리 4번지에 있습니다. "
                "교육 과정을 운영하고 교직원과 학생에게 학습 공간을 제공합니다.",
            ),
        },
        "thien-lam-pagoda": {
            "en": (
                "Visit Thien Lam Pagoda",
                "Thien Lam Pagoda is a Buddhist place of worship on Pham Hung "
                "Street in District 8. Its calm religious setting offers visitors "
                "a place for reflection amid the surrounding urban neighborhood.",
            ),
        },
        "an-phu-pagoda": {
            "en": (
                "Discover An Phu Pagoda",
                "An Phu Pagoda, also known as the Ceramic Pagoda, was founded in "
                "1847. Its surfaces are decorated with carefully assembled ceramic "
                "fragments, creating one of District 8's distinctive sacred spaces.",
            ),
        },
        "vo-van-kiet-park": {
            "en": (
                "Explore Vo Van Kiet Park",
                "Vo Van Kiet Park is a public green space beside Vo Van Kiet "
                "Boulevard and the Tau Hu Canal. Its paths and open areas provide "
                "a convenient setting for walking, exercise, and neighborhood recreation.",
            ),
        },
        "chanh-hung-park": {
            "en": (
                "Explore Chanh Hung Park",
                "Chanh Hung Park is a neighborhood green space in the former "
                "District 8 area. Its trees and open paths provide nearby residents "
                "with a place for walking, light exercise, and everyday recreation.",
            ),
            "vi": (
                "Khám phá Công viên Chánh Hưng",
                "Công viên Chánh Hưng là không gian xanh trong khu dân cư thuộc "
                "khu vực Quận 8 trước đây. Cây xanh và các lối đi thoáng đãng tạo "
                "điều kiện để người dân đi bộ, tập thể dục nhẹ và vui chơi hằng ngày.",
            ),
        },
    }

    # Tạo bản nháp version 1 cho từng ngôn ngữ được khai báo của mỗi POI.
    for poi_index, (seed_key, poi) in enumerate(pois.items()):
        for language_index, (language_code, (title, script)) in enumerate(
            content_specs[seed_key].items()
        ):
            language = languages[language_code]
            content = get_or_create(
                session,
                PoiContent,
                {
                    "poi_id": poi.id,
                    "language_id": language.id,
                    "content_version": 1,
                },
                {
                    "narration_title": title,
                    "narration_script": script,
                    "content_status": "DRAFT",
                    "created_by": admin.id,
                    "approved_by": None,
                    "published_by": None,
                    "created_at": SEED_TIME + timedelta(
                        days=poi_index, minutes=language_index
                    ),
                    "approved_at": None,
                    "published_at": None,
                },
            )
            # Không ghi đè nội dung đã đi vào workflow hoặc đã được xuất bản.
            if content.content_status == "DRAFT":
                content.narration_title = title
                content.narration_script = script

            audio_spec = ACTIVE_DEMO_AUDIO.get(seed_key)
            if language_code != "en" or audio_spec is None:
                continue

            # Demo POI cần narration đã publish để API public và offline package
            # có thể sử dụng ngay. Metadata approved vẫn được giữ đầy đủ.
            if content.content_status == "DRAFT":
                content.content_status = "PUBLISHED"
                content.approved_by = admin.id
                content.published_by = admin.id
                content.approved_at = content.created_at + timedelta(hours=1)
                content.published_at = content.created_at + timedelta(hours=2)

            audio = session.scalar(
                select(ContentAudio).where(ContentAudio.poi_content_id == content.id)
            )
            if audio is None:
                checksum = audio_spec["checksum"]
                audio_created_at = content.created_at + timedelta(hours=2)
                audio = ContentAudio(
                    id=seed_id(
                        ContentAudio,
                        {"poi_content_id": content.id},
                        {"created_at": audio_created_at},
                    ),
                    poi_content_id=content.id,
                    audio_url=f"{audio_base_url}/{checksum}.mp3",
                    audio_size=audio_spec["size"],
                    audio_source_type="TTS",
                    audio_duration_sec=audio_spec["duration_sec"],
                    audio_mime_type="audio/mpeg",
                    audio_checksum_sha256=checksum,
                    created_at=audio_created_at,
                    last_updated_at=audio_created_at,
                )
                session.add(audio)

            # Không bật lại POI nếu quản trị viên đã đưa English content ra khỏi
            # trạng thái phân phối trong một lần sử dụng sau seed.
            if content.content_status == "PUBLISHED":
                poi.poi_status = "ACTIVE"
                poi.last_updated_by = admin.id
                poi.last_updated_at = content.published_at or SEED_TIME


def remove_unreferenced_legacy_catalog(session: Session) -> None:
    """Xóa catalog demo cũ chỉ khi không còn bản ghi nghiệp vụ tham chiếu."""
    for code in ("HAN", "NBI", "HUE", "DAD", "HCM", "CTO"):
        region = session.scalar(select(Region).where(Region.region_code == code))
        if region is None:
            continue
        has_poi = session.scalar(
            select(PointOfInterest.id).where(PointOfInterest.region_id == region.id).limit(1)
        )
        has_package = session.scalar(
            select(OfflinePackage.id).where(OfflinePackage.region_id == region.id).limit(1)
        )
        if has_poi is None and has_package is None:
            session.delete(region)
    for code in ("LANDMARK", "NATURE"):
        category = session.scalar(
            select(PoiCategory).where(PoiCategory.category_code == code)
        )
        if category is None:
            continue
        has_mapping = session.scalar(
            select(PoiCategoryMapping.poi_id)
            .where(PoiCategoryMapping.poi_category_id == category.id)
            .limit(1)
        )
        has_package = session.scalar(
            select(OfflinePackage.id)
            .where(OfflinePackage.category_id == category.id)
            .limit(1)
        )
        if has_mapping is None and has_package is None:
            session.delete(category)


def run_seed() -> None:
    with session_scope() as session:
        users = seed_identity(session)
        languages, regions, categories = seed_catalog(session)
        pois = seed_pois(session, users, regions, categories)
        seed_content(session, users, languages, pois)
        remove_unreferenced_legacy_catalog(session)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Seed example narration data")
    parser.add_argument(
        "--reconcile-language-statuses",
        action="store_true",
        help="Convert known legacy language statuses before Alembic 0005; do not seed",
    )
    args = parser.parse_args()
    if args.reconcile_language_statuses:
        with session_scope() as session:
            updated = reconcile_legacy_language_statuses(session)
        print(f"Normalized {updated} legacy language rows.")
    else:
        run_seed()
        print("Seed completed successfully.")
