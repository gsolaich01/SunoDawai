import io
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from fastapi.testclient import TestClient
from tests.fixture import IMAGE, SAMPLE_HINDI, sample_lines, upload_sample
from app.main import app
from app.medvoice.schemas import PrescriptionExtraction


class UploadTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        env = patch.dict(os.environ, DATA_DIR=self.folder.name, GEMINI_API_KEY="")
        env.start()
        self.addCleanup(env.stop)
        self.client = TestClient(app).__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)
        self.client.get("/")
        self.image = IMAGE.read_bytes()

    def upload(self, consent=True, payload=None):
        return self.client.post(
            "/api/upload",
            data={"consent": consent},
            files={
                "file": (
                    "example.png",
                    io.BytesIO(self.image if payload is None else payload),
                    "image/png",
                )
            },
        )

    def test_upload_errors_preserve_plan(self):
        upload_sample(self.client).raise_for_status()
        before = self.client.get("/api/review").json()["plan"]
        self.assertEqual(self.upload().status_code, 503)
        with patch.dict(os.environ, GEMINI_API_KEY="test"):
            self.assertEqual(self.upload(False).status_code, 422)
            self.assertEqual(self.upload(payload=b"broken").status_code, 422)
            with patch("app.main.extract_image", side_effect=RuntimeError("offline")):
                self.assertEqual(self.upload().status_code, 502)
        self.assertEqual(self.client.get("/api/review").json()["plan"], before)

    def test_live_fixture_clock(self):
        with (
            patch.dict(os.environ, GEMINI_API_KEY="test"),
            patch(
                "app.main.extract_image",
                return_value=PrescriptionExtraction(medicines=sample_lines()),
            ),
        ):
            self.assertEqual(self.upload().status_code, 200)
        review = self.client.get("/api/review").json()
        item = review["items"][0]
        self.assertEqual(item["spoken"], "")
        now = datetime.now(timezone.utc)
        self.client.post(
            "/api/lines/" + item["id"] + "/approve",
            json=dict(
                version=1,
                checked=True,
                spoken=SAMPLE_HINDI,
                scheduled=(now + timedelta(minutes=1)).isoformat(),
            ),
        ).raise_for_status()
        path = "/api/response/" + item["id"]
        self.assertEqual(
            self.client.post(path, json=dict(version=2, action="taken")).status_code,
            409,
        )
        with patch("app.main.utc_now", return_value=now + timedelta(minutes=2)):
            self.client.post(
                path, json=dict(version=2, action="snooze")
            ).raise_for_status()
            self.assertEqual(
                self.client.post(
                    path, json=dict(version=3, action="taken")
                ).status_code,
                409,
            )
        with patch("app.main.utc_now", return_value=now + timedelta(minutes=13)):
            self.client.post(
                path, json=dict(version=3, action="taken")
            ).raise_for_status()
        with TestClient(app) as after_restart:
            after_restart.cookies.update(self.client.cookies)
            self.assertTrue(
                after_restart.get("/api/patient").json()["items"][0]["taken_at"]
            )
