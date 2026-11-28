"""Round-trip the actual Gemini SDK request/response through an in-process transport."""

import json
import os
import unittest
from unittest.mock import patch

from google import genai
import httpx
from tests.fixture import IMAGE, sample_lines
from app.medvoice.schemas import PrescriptionExtraction
from app.medvoice.gemini_extract import extract_image


class AdapterTests(unittest.TestCase):
    def test_round_trip(self):
        sample = PrescriptionExtraction(medicines=sample_lines())

        def provider(req):
            body = json.loads(req.content)
            self.assertTrue(body["contents"][0]["parts"][0]["inlineData"]["data"])
            self.assertEqual(
                body["generationConfig"]["responseMimeType"], "application/json"
            )
            return httpx.Response(
                200,
                json={
                    "candidates": [
                        {
                            "content": {
                                "role": "model",
                                "parts": [{"text": sample.model_dump_json()}],
                            },
                            "finishReason": "STOP",
                        }
                    ]
                },
            )

        with httpx.Client(transport=httpx.MockTransport(provider)) as session:
            client = genai.Client(
                api_key="test",
                http_options={
                    "httpx_client": session,
                    "async_client_args": {"trust_env": False},
                },
            )
            with (
                patch.dict(os.environ, GEMINI_API_KEY="test"),
                patch("google.genai.Client", return_value=client),
            ):
                self.assertEqual(extract_image(IMAGE), sample)
            client.close()
