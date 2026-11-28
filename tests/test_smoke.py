"""End to end through the real HTTP app (in process): upload, review gate, approval,
speech, revisions, snooze, concurrent responses, isolation and replacement.
Gemini extraction is mocked; speech uses the local eSpeak voice. Fictional data only."""

import concurrent.futures
import io
import os
import tempfile
import unittest
import wave
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.main import app
from tests.fixture import SAMPLE_HINDI, upload_sample


class Browser:
    def __init__(self):
        self.client = TestClient(app).__enter__()
        self.client.get("/")

    def close(self):
        self.client.__exit__(None, None, None)

    def call(self, path, data=None, expected=200):
        response = (
            self.client.get(path) if data is None else self.client.post(path, json=data)
        )
        assert response.status_code == expected, (path, response.status_code, response.text[:150])
        kind = response.headers.get("content-type", "")
        return response.json() if "json" in kind else response.content


def check_audio(blob):
    with wave.open(io.BytesIO(blob)) as wav:
        assert wav.getframerate() >= 16000 and wav.getnframes() > wav.getframerate()
        assert max(wav.readframes(wav.getnframes())) > 20


class SmokeTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        env = patch.dict(
            os.environ, DATA_DIR=folder.name, GEMINI_API_KEY="", SARVAM_API_KEY=""
        )
        env.start()
        self.addCleanup(env.stop)

    def test_full_flow(self):
        b, other = Browser(), Browser()
        self.addCleanup(b.close)
        self.addCleanup(other.close)
        assert not b.call("/api/review")["live_enabled"]
        upload_sample(b.client).raise_for_status()
        state = b.call("/api/review")
        first, unclear = state["items"]
        assert b.call("/api/source").startswith(b"\xff\xd8")  # re-encoded JPEG
        assert other.call("/api/patient")["items"] == []
        other.call("/api/source", expected=404)
        now = datetime.now(timezone.utc)
        scheduled = (now - timedelta(minutes=1)).isoformat()  # already due
        approve = dict(version=1, checked=True, scheduled=scheduled, spoken=SAMPLE_HINDI)
        clear_path = "/api/lines/" + first["id"]
        unclear_path = "/api/lines/" + unclear["id"]
        audio_path = "/api/audio/" + first["id"] + "/"
        b.call(unclear_path + "/approve", approve, 409)
        b.call(unclear_path + "/hold", {"version": 1})
        b.call(clear_path + "/approve", dict(approve, checked=False), 422)
        assert b.call("/api/patient")["items"] == []
        b.call(clear_path + "/approve", approve)
        b.call(clear_path + "/approve", approve, 409)
        patient = b.call("/api/patient")["items"]
        assert len(patient) == 1 and patient[0]["spoken"] == SAMPLE_HINDI
        original = b.call(audio_path + "2")
        check_audio(original)
        other.call(audio_path + "2", expected=404)
        b.call(clear_path + "/edit", {"version": 2})
        b.call(audio_path + "2", expected=409)
        assert not b.call("/api/patient")["items"]
        b.call(
            clear_path + "/approve",
            dict(approve, version=3, spoken="यह बदले हुए शब्दों की आवाज़ का परीक्षण है।"),
        )
        edited = b.call(audio_path + "4")
        check_audio(edited)
        assert edited != original
        action = "/api/response/" + first["id"]
        b.call(action, {"version": 4, "action": "snooze"})
        snoozed = b.call("/api/patient")["items"][0]
        delta = datetime.fromisoformat(snoozed["snooze_until"]) - datetime.now(timezone.utc)
        assert 595 < delta.total_seconds() <= 600
        b.call(action, {"version": 5, "action": "taken"}, 409)  # still snoozed

        def try_taken():
            response = b.client.post(action, json={"version": 5, "action": "taken"})
            return {200: "saved", 409: "stale"}[response.status_code]

        with patch("app.main.utc_now", return_value=now + timedelta(minutes=11)):
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                assert sorted(pool.map(lambda _: try_taken(), range(2))) == ["saved", "stale"]
        assert b.call("/api/patient")["items"][0]["taken_at"]
        b.call(clear_path + "/edit", {"version": 6}, 409)
        assert upload_sample(b.client).status_code == 409  # stale previous_id
        upload_sample(b.client, state["plan"]["id"]).raise_for_status()
        assert not b.call("/api/patient")["items"]

    def test_old_built_in_sample_plans_are_cleared_on_startup(self):
        from app.store import initialize, transaction

        initialize()
        with transaction(True) as db:
            db.execute("INSERT INTO plans(owner,id,sample,image) VALUES('o','p',1,NULL)")
            db.execute(
                "INSERT INTO lines(id,owner,position,evidence,reasons) VALUES('l','o',0,'{}','[]')"
            )
        initialize()
        with transaction() as db:
            assert db.execute("SELECT COUNT(*) FROM plans").fetchone()[0] == 0
            assert db.execute("SELECT COUNT(*) FROM lines").fetchone()[0] == 0


if __name__ == "__main__":
    unittest.main()
