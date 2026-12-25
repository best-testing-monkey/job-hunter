import pytest


@pytest.fixture(autouse=True)
def no_remote_database(monkeypatch):
    """Tests must never touch a database configured in the caller's shell."""
    monkeypatch.delenv("JOBHUNTER_DATABASE_URL", raising=False)


@pytest.fixture(autouse=True)
def _private_instance(tmp_path_factory, monkeypatch):
    """Lock files of the service layer stay out of the real instance directory."""
    from webapp import service

    monkeypatch.setattr(service, "INSTANCE", tmp_path_factory.mktemp("instance"))


@pytest.fixture(autouse=True)
def _sequential_fetch(monkeypatch):
    """Whether a fetch overlaps must not depend on the machine running the tests."""
    monkeypatch.setenv("JOBHUNTER_PARALLEL", "off")
