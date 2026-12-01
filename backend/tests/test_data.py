import io
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from growthdesk.data import fetch_yahoo


class DataErrorTests(unittest.TestCase):
    def test_yahoo_connection_error_has_actionable_message(self):
        with patch("growthdesk.data.urlopen", side_effect=URLError("offline")):
            with self.assertRaisesRegex(ValueError, "Yahoo history for SPY is unavailable"):
                fetch_yahoo("SPY")

    def test_yahoo_http_error_has_actionable_message(self):
        response = HTTPError("https://example.invalid", 401, "Unauthorized", {}, io.BytesIO())
        with patch("growthdesk.data.urlopen", side_effect=response):
            with self.assertRaisesRegex(ValueError, "Yahoo history for SPY returned HTTP 401"):
                fetch_yahoo("SPY")


if __name__ == "__main__":
    unittest.main()
