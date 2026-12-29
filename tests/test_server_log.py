"""Searches carry names, phones and birth dates in the address. Keep them out of the log."""
import datetime
import re
from pathlib import Path
from types import SimpleNamespace

from django.conf import settings
from django.test import SimpleTestCase
from gunicorn.config import Config
from gunicorn.glogging import Logger


class ServerLogTest(SimpleTestCase):
    def test_log_line_holds_no_search_text(self):
        script = (Path(settings.BASE_DIR) / "entrypoint.sh").read_text()
        log_format = re.search(r"--access-logformat '([^']+)'", script).group(1)
        address = "/participants/check-duplicate/?first_name=Zebulon"
        config = Config()
        config.set("access_log_format", log_format)
        log = Logger(config)
        line = log_format % log.atoms_wrapper_class(log.atoms(
            SimpleNamespace(status="200 OK", sent=10, headers=[]),
            SimpleNamespace(headers=[("REFERER", f"https://x{address}")]),
            {"REQUEST_METHOD": "GET", "RAW_URI": address, "QUERY_STRING": "first_name=Zebulon",
             "PATH_INFO": "/participants/check-duplicate/", "HTTP_REFERER": f"https://x{address}",
             "SERVER_PROTOCOL": "HTTP/1.1"},
            datetime.timedelta(seconds=1),
        ))
        self.assertIn("GET /participants/check-duplicate/", line)
        self.assertNotIn("Zebulon", line)
