import os

import fakeredis
import pytest
from fastapi.testclient import TestClient
from rq import Queue
from rq.serializers import JSONSerializer

os.environ["API_KEY"] = "unit-test-key-only-not-for-production"
os.environ["X_ACCEL"] = "false"
os.environ["PUBLIC_BASE_URL"] = "http://testserver"


@pytest.fixture()
def api_client(tmp_path, monkeypatch):
    from app import jobs, main
    from app.config import cfg

    db = fakeredis.FakeRedis()
    queue = Queue("media", connection=db, serializer=JSONSerializer)
    for module in (main, jobs):
        monkeypatch.setattr(module, "db", db)
        monkeypatch.setattr(module, "queue", queue)
    monkeypatch.setattr(cfg, "data_dir", tmp_path)
    headers = {"Authorization": "Bearer " + cfg.api_key.get_secret_value(), "X-Getlink-Owner": "one"}
    with TestClient(main.app, headers=headers) as client:
        yield client
