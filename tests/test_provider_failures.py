"""Exercise provider error handling with local fixtures and real API routes."""

from contextlib import closing
from io import BytesIO
import json
from unittest import TestCase
from unittest.mock import patch
from urllib.error import URLError

from fastapi.testclient import TestClient

from backend.main import app
from backend.studio_api import osm_ways


class ProviderFailuresTest(TestCase):
    def test_sentinel_reports_quota_credentials_and_outage_separately(self):
        request = {"latitude":14.6,"longitude":121,"size":64,"start_date":"2025-02-01","end_date":"2025-03-01"}
        cases = (("quota exceeded",429,"limiting requests"),("permission denied",503,"project or credentials"),
                 ("temporary timeout",502,"could not retrieve"))
        with closing(TestClient(app)) as client, patch("backend.sentinel._earth_engine",return_value=object()):
            for message, status, detail in cases:
                with self.subTest(status=status), patch("backend.sentinel._request_pixels",side_effect=RuntimeError(message)):
                    response = client.post("/api/imagery/sentinel",json=request)
                    self.assertEqual(response.status_code,status)
                    self.assertIn(detail,response.json()["detail"])

    def test_overpass_primary_failure_falls_back_and_does_not_cache_an_outage(self):
        osm_ways.cache_clear()
        self.addCleanup(osm_ways.cache_clear)
        way = {"id":123,"geometry":[{"lat":14.6,"lon":120.9},{"lat":14.62,"lon":120.91}],"tags":{"name":"Fixture River"}}
        with patch("backend.studio_api.urlopen",side_effect=URLError("timeout")) as unavailable:
            from fastapi import HTTPException
            with self.assertRaises(HTTPException) as blocked:
                osm_ways(14.6,120.9,"river",1)
            self.assertEqual(blocked.exception.status_code,503)
            self.assertEqual(unavailable.call_count,2)
        with patch("backend.studio_api.urlopen",side_effect=[URLError("timeout"), BytesIO(json.dumps({"elements":[way]}).encode())]) as recovered:
            self.assertEqual(osm_ways(14.6,120.9,"river",1)[0]["region"],"Fixture River")
            self.assertEqual(osm_ways(14.6,120.9,"river",1)[0]["candidate_label"],"River")
            self.assertEqual(recovered.call_count,2)
