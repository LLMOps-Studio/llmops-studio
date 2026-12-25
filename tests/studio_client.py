"""A test client of studio-core with a signed-in platform admin."""

import shutil
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import ClassVar

from fastapi.testclient import TestClient
from node_fakes import FakeGatewayAdmin, FakeLabDirectory, FakeModelDirectory

from evenbeam.config.settings import StudioConfig
from evenbeam.db import Migrator
from evenbeam.engine import NodeCatalog
from evenbeam.server import StudioApp


class StudioTestClient:
    # Memory-backed folder when the host has one: SQLite commits on some
    # disks (WSL) take ~0.4 s each, which makes the API tests very slow.
    FAST_DIR = Path("/dev/shm")
    ADMIN = "admin"
    _template: ClassVar[tempfile.TemporaryDirectory | None] = None
    ADMIN_PASSWORD = "admin-password-for-tests"

    @classmethod
    @contextmanager
    def admin(
        cls,
        folder: Path,
        catalog: NodeCatalog | None = None,
        gateway=None,
        labs=None,
        **settings,
    ):
        """Yield (client, studio); the client is signed in as the admin and
        sends the CSRF header on every request. ``settings`` override
        fields of StudioConfig."""
        scratch = None
        if cls.FAST_DIR.is_dir():
            scratch = Path(tempfile.mkdtemp(dir=cls.FAST_DIR, prefix="studio-test-"))
            folder = scratch
        cls._migrated(folder / "studio.db")
        config = StudioConfig(
            database_url=f"sqlite+aiosqlite:///{folder / 'studio.db'}",
            admin_username=cls.ADMIN,
            admin_password=cls.ADMIN_PASSWORD,
            **settings,
        )
        studio = StudioApp(config=config, catalog=catalog)
        # Gates ask the gateway what a model name means; tests do not reach one.
        studio.gates.resolver.gateway = gateway or FakeModelDirectory()
        studio.providers.gateway = studio.gates.resolver.gateway
        studio.providers.admin = FakeGatewayAdmin()
        # Every lab runs, unless a test names the installed ones.
        studio.runs.labs = studio.system.labs = labs or FakeLabDirectory()
        try:
            with TestClient(studio.build()) as client:
                cls.sign_in(client, cls.ADMIN, cls.ADMIN_PASSWORD)
                yield client, studio
        finally:
            if scratch is not None:
                shutil.rmtree(scratch, ignore_errors=True)

    @classmethod
    def _migrated(cls, path: Path) -> None:
        """An empty database with every migration. They run once in a test
        process; each test gets a copy. test_migrations tests them."""
        if path.exists():
            return
        if cls._template is None:
            cls._template = tempfile.TemporaryDirectory(
                prefix="studio-template-",
                dir=cls.FAST_DIR if cls.FAST_DIR.is_dir() else None,
            )
            Migrator(
                f"sqlite+aiosqlite:///{Path(cls._template.name) / 'studio.db'}"
            ).upgrade()
        shutil.copyfile(Path(cls._template.name) / "studio.db", path)

    @classmethod
    def join(cls, client: TestClient, team: str, role: str = "lead") -> None:
        """The admin joins ``team``: an admin sees only the projects of its
        own teams."""
        response = client.put(
            f"/api/v1/teams/{team}/members/{cls.ADMIN}", json={"role": role}
        )
        assert response.status_code == 200, response.text

    @staticmethod
    def sign_in(client: TestClient, username: str, password: str) -> None:
        response = client.post(
            "/api/v1/auth/login", json={"username": username, "password": password}
        )
        assert response.status_code == 200, response.text
        client.headers["X-CSRF-Token"] = client.cookies["studio_csrf"]
