"""
Root pytest configuration shared by all test directories.

This module sets up a PostgreSQL test database using podman, and the Flask app fixtures.
"""
import os
import subprocess
import time
from pathlib import Path

import pytest

from rhinventory.app import create_app
from rhinventory.extensions import db
from rhinventory.db import User, Organization
from rhinventory.models.file import pyzbar


REPO_ROOT = Path(__file__).parent

# PostgreSQL test container configuration (for local development)
POSTGRES_CONTAINER_NAME = "rhinventory_test_db"
POSTGRES_VERSION = "16"
POSTGRES_PORT = "5433"  # Use non-default port to avoid conflicts
POSTGRES_USER = "rhinventory_test"
POSTGRES_PASSWORD = "test_password"
POSTGRES_DB = "rhinventory_test"


def start_postgres_container():
    """Start PostgreSQL container using podman."""
    # Try to start existing container, or create new one if it doesn't exist
    result = subprocess.run(
        ["podman", "start", POSTGRES_CONTAINER_NAME],
        capture_output=True,
        check=False
    )

    if result.returncode != 0:
        # Container doesn't exist, create it
        subprocess.run([
            "podman", "run",
            "--name", POSTGRES_CONTAINER_NAME,
            "-e", f"POSTGRES_USER={POSTGRES_USER}",
            "-e", f"POSTGRES_PASSWORD={POSTGRES_PASSWORD}",
            "-e", f"POSTGRES_DB={POSTGRES_DB}",
            "-p", f"{POSTGRES_PORT}:5432",
            "-d",
            f"postgres:{POSTGRES_VERSION}"
        ], check=True)

    # Wait for PostgreSQL to be ready
    for _ in range(30):
        result = subprocess.run(
            ["podman", "exec", POSTGRES_CONTAINER_NAME, "pg_isready", "-U", POSTGRES_USER],
            capture_output=True,
            check=False
        )
        if result.returncode == 0:
            time.sleep(1)  # Give it a moment to fully initialize
            return
        time.sleep(1)

    raise RuntimeError("PostgreSQL container failed to start in time")


def get_database_url():
    """Get the database URL for the test database."""
    return f"postgresql://{POSTGRES_USER}:{POSTGRES_PASSWORD}@localhost:{POSTGRES_PORT}/{POSTGRES_DB}"


@pytest.fixture(scope="session")
def database_url():
    """Provide database URL for tests."""
    # Use TEST_DATABASE_URL if set (e.g., in CI or custom environments)
    env_db_url = os.getenv("TEST_DATABASE_URL")
    if env_db_url:
        return env_db_url

    # Otherwise, start local podman container
    start_postgres_container()
    return get_database_url()


class TestAppConfig:
    """Test configuration for the Flask app."""
    TESTING = True
    GITHUB_CLIENT_ID = None
    GITHUB_CLIENT_SECRET = None
    FILES_DIR = "files"
    SECRET_KEY = "test-secret-key-for-testing-only"
    SENTRY_DSN = None
    DROPZONE_PATH = "dropzone"
    WTF_CSRF_ENABLED = False  # Disable CSRF for testing
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    DEFAULT_FILE_STORE = "local"
    FILE_STORE_LOCATIONS = {"local": "files", "local_nas": "files2"}
    X_ACCEL_REDIRECT_LOCATIONS: dict[str, str] = {}


@pytest.fixture()
def app(database_url):
    """Create and configure a test Flask application instance."""
    # Set database URL in config
    TestAppConfig.SQLALCHEMY_DATABASE_URI = database_url

    app = create_app(config_object=TestAppConfig)

    with app.app_context():
        # Create dropzone directory
        os.makedirs(app.config['DROPZONE_PATH'], exist_ok=True)

        # Drop all tables and recreate them for a clean state
        db.drop_all()
        db.create_all()

        # Create test user
        user = User(username="pytest", read_access=True, write_access=True, admin=True)
        db.session.add(user)

        # Create test organization
        org = Organization(name="Testing z.s.")
        db.session.add(org)

        db.session.commit()

        user_id = user.id

    # Set up automatic login for tests
    @app.login_manager.request_loader
    def load_user_from_request(request):
        return db.session.get(User, user_id)

    yield app

    # Cleanup after test
    with app.app_context():
        db.session.remove()
        db.drop_all()


@pytest.fixture()
def client(app):
    """Create a test client for the app."""
    return app.test_client()


@pytest.fixture()
def anonymous_client(app):
    """Create a test client that isn't logged in automatically (don't combine with `client`)."""
    app.login_manager.request_loader(lambda request: None)
    return app.test_client()


@pytest.fixture()
def runner(app):
    """Create a test CLI runner for the app."""
    return app.test_cli_runner()


@pytest.fixture()
def db_session(app):
    """Provide a database session for tests."""
    with app.app_context():
        yield db.session


@pytest.fixture()
def read_only_user(app, db_session):
    """Log requests in as a user without write access (combine with `client`)."""
    user = User(username="reader", read_access=True, write_access=False)
    db_session.add(user)
    db_session.commit()
    user_id = user.id
    app.login_manager.request_loader(lambda request: db_session.get(User, user_id))


@pytest.fixture()
def zbar():
    """Barcode detection silently does nothing without zbar, so fail loudly instead."""
    assert pyzbar is not None, "pyzbar failed to import, is the zbar library installed? (e.g. libzbar0 on Debian/Ubuntu)"


@pytest.fixture(scope="session")
def label_renderer():
    """Render labels with one browser for the whole session, rather than leaving it to exit."""
    from rhinventory.labels import render
    yield render.render_png
    render.close()


@pytest.fixture()
def test_photos_dir() -> Path:
    """Photos of assets with their barcodes visible, named by asset."""
    return REPO_ROOT / "data" / "test_photos"


@pytest.fixture()
def test_image() -> Path:
    return REPO_ROOT / "tests" / "data" / "test_image.png"


@pytest.fixture()
def file_store_down(app, monkeypatch):
    """Make the local file store act like a network mount whose server is down.

    Call the returned function with "hang" to make looking up files in the store block,
    as in rclone's FUSE mount when the NAS doesn't answer, or with "eio" to make it fail
    with EIO, as it does once rclone gives up.  Requests wait 0.1 s on the store.
    """
    import errno
    import threading

    store_dir = os.path.abspath(app.config['FILE_STORE_LOCATIONS']['local'])
    release = threading.Event()
    mode: list[str] = []
    real_stat = os.stat

    def stat(path, *args, **kwargs):
        if mode and os.path.abspath(path).startswith(store_dir):
            if mode[0] == "hang":
                release.wait()
            else:
                raise OSError(errno.EIO, "Input/output error", path)
        return real_stat(path, *args, **kwargs)

    monkeypatch.setattr(os, "stat", stat)
    app.extensions['file_store_health'].timeout = 0.1

    def set_mode(how: str) -> None:
        assert how in ("hang", "eio")
        mode[:] = [how]

    yield set_mode
    release.set()
