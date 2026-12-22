from unittest.mock import patch

import pytest

from webapp import create_app, db
from webapp import routes


@pytest.fixture(autouse=True)
def _clean_registry():
    routes._ACTIVE_REMATCHES.clear()
    yield
    routes._ACTIVE_REMATCHES.clear()


def _app(tmp_path):
    app = create_app()
    app.config["DATABASE"] = str(tmp_path / "test.db")
    app.config["RESUMES_DIR"] = str(tmp_path / "resumes")
    conn = db.get_connection(app.config["DATABASE"])
    db.init_db(conn)
    resume_id = db.create_resume(conn, app.config["RESUMES_DIR"], "R", "# R")
    conn.close()
    return app, resume_id


class _HeldThread:
    """A thread that never finishes: stands in for a rematch still in progress."""
    started = 0

    def __init__(self, *a, **k):
        pass

    def start(self):
        type(self).started += 1


def test_second_rematch_while_running_does_not_start_another_thread(tmp_path):
    app, rid = _app(tmp_path)
    client = app.test_client()
    _HeldThread.started = 0
    with patch("threading.Thread", _HeldThread):
        r1 = client.post(f"/resumes/{rid}/rematch")
        r2 = client.post(f"/resumes/{rid}/rematch")
    assert r1.status_code == r2.status_code == 302
    assert _HeldThread.started == 1


def test_rematch_allowed_again_after_finish(tmp_path):
    app, rid = _app(tmp_path)
    client = app.test_client()

    class SyncThread:
        def __init__(self, *a, **k):
            self.target, self.args = k["target"], k["args"]

        def start(self):
            self.target(*self.args)

    with patch("webapp.matcher.run_embed_match", return_value=[]) as m, \
         patch("threading.Thread", SyncThread):
        client.post(f"/resumes/{rid}/rematch")
        client.post(f"/resumes/{rid}/rematch")
    assert m.call_count == 2


def test_stale_db_flag_does_not_block_rematch(tmp_path):
    """A server killed mid-rematch leaves rematch_running=1; a new process must still run."""
    app, rid = _app(tmp_path)
    conn = db.get_connection(app.config["DATABASE"])
    db.set_rematch_running(conn, rid, True)
    conn.close()
    _HeldThread.started = 0
    with patch("threading.Thread", _HeldThread):
        app.test_client().post(f"/resumes/{rid}/rematch")
    assert _HeldThread.started == 1


def test_different_resumes_can_run_independently(tmp_path):
    app, rid = _app(tmp_path)
    conn = db.get_connection(app.config["DATABASE"])
    rid2 = db.create_resume(conn, app.config["RESUMES_DIR"], "R2", "# R2")
    conn.close()
    _HeldThread.started = 0
    client = app.test_client()
    with patch("threading.Thread", _HeldThread):
        client.post(f"/resumes/{rid}/rematch")
        client.post(f"/resumes/{rid2}/rematch")
    assert _HeldThread.started == 2


def test_failed_thread_start_releases_the_slot(tmp_path):
    app, rid = _app(tmp_path)

    class Boom:
        def __init__(self, *a, **k):
            pass

        def start(self):
            raise RuntimeError("can't start thread")

    client = app.test_client()
    with patch("threading.Thread", Boom):
        response = client.post(f"/resumes/{rid}/rematch")
    assert response.status_code == 500
    assert rid not in routes._ACTIVE_REMATCHES
    conn = db.get_connection(app.config["DATABASE"])
    assert db.get_resume(conn, rid)["rematch_running"] == 0
    conn.close()
