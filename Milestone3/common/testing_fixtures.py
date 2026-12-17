"""pytest fixtures (loaded via root conftest pytest_plugins)."""
import pytest

from common import testing


@pytest.fixture(autouse=True)
def _sh_test_env(monkeypatch):
    monkeypatch.setenv("ENV_NAME", "test")
    monkeypatch.delenv("GATEWAY_KEY", raising=False)
    monkeypatch.setenv("ENFORCE_GATEWAY_KEY", "false")
    testing.install_test_keys()
    yield


@pytest.fixture
def token_for():
    """token_for('doctor', patient_id=None, sub=...) -> JWT string"""
    return testing.mint_token


@pytest.fixture
def auth_headers_for():
    return testing.auth_headers


@pytest.fixture
def memory_bus():
    from common.events.bus import InMemoryBus
    return InMemoryBus()
