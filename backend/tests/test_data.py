import io
import importlib.util
import ssl
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.request import Request

from growthdesk.data import fetch_yahoo
from growthdesk.net import open_https


class DataErrorTests(unittest.TestCase):
    @unittest.skipUnless(importlib.util.find_spec("certifi"), "CA bundle not installed")
    def test_packaged_https_retries_with_certifi_after_system_ca_failure(self):
        response = io.BytesIO(b"ok")
        certificate_error = URLError(ssl.SSLCertVerificationError("certificate verify failed"))
        with patch("growthdesk.net.urlopen", side_effect=[certificate_error, response]) as opener:
            with open_https(Request("https://example.invalid"), timeout=1) as result:
                self.assertEqual(result.read(), b"ok")
        self.assertEqual(opener.call_count, 2)
        self.assertIsInstance(opener.call_args.kwargs["context"], ssl.SSLContext)

    def test_yahoo_connection_error_has_actionable_message(self):
        with patch("growthdesk.data.open_https", side_effect=URLError("offline")):
            with self.assertRaisesRegex(ValueError, "Yahoo history for SPY is unavailable"):
                fetch_yahoo("SPY")

    def test_yahoo_http_error_has_actionable_message(self):
        response = HTTPError("https://example.invalid", 401, "Unauthorized", {}, io.BytesIO())
        with patch("growthdesk.data.open_https", side_effect=response):
            with self.assertRaisesRegex(ValueError, "Yahoo history for SPY returned HTTP 401"):
                fetch_yahoo("SPY")

    def test_yahoo_tries_second_host_before_falling_back(self):
        urls = []

        def fail(request, **kwargs):
            urls.append(request.full_url)
            raise URLError("offline")

        with patch("growthdesk.data.open_https", side_effect=fail):
            with self.assertRaisesRegex(ValueError, "both Yahoo hosts failed"):
                fetch_yahoo("SPY")
        self.assertIn("query1.finance.yahoo.com", urls[0])
        self.assertIn("query2.finance.yahoo.com", urls[1])


if __name__ == "__main__":
    unittest.main()
