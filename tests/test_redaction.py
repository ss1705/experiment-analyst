import io
import logging
import os
import unittest
from unittest import mock

from uvicorn.logging import AccessFormatter

from src.security import redaction

# Joined here so that secret scans of the repository do not report this made-up key.
KEY, PASSWORD = "sk-" + "test-0123456789abcdefghij", "reviewer password 42"
RUN = "0123456789abcdef0123456789abcdef"


class RedactionTest(unittest.TestCase):
    def test_no_secret_reaches_a_log_line_from_any_logger(self):
        previous = logging.getLogRecordFactory()
        self.addCleanup(logging.setLogRecordFactory, previous)
        redaction.install()
        installed = logging.getLogRecordFactory()
        redaction.install()
        self.assertIs(logging.getLogRecordFactory(), installed)  # not wrapped twice

        out = io.StringIO()
        handler = logging.StreamHandler(out)
        names = ("analyst", "some.library", "uvicorn.error", "uvicorn.access")
        for name in names:
            logger = logging.getLogger(name)
            logger.addHandler(handler)
            self.addCleanup(logger.removeHandler, handler)
            self.addCleanup(setattr, logger, "propagate", logger.propagate)
            logger.propagate = False
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": KEY, "REVIEWER_TOKEN": PASSWORD}):
            for name in names[:3]:
                log = logging.getLogger(name)
                log.error("key %s and %r", KEY, {"password": PASSWORD})
                log.error(f"written in: {PASSWORD}")
                log.error("Incorrect API key provided: %s. Header: Bearer %s",
                          "sk-abc*****wxyz", "tok.abcdefgh1234")
                try:
                    raise ValueError(f"bad key {KEY}")
                except ValueError:
                    log.exception("failed")
                log.warning("ordinary line %d of %s", 3, "ten")
            access = logging.getLogger("uvicorn.access")
            handler.setFormatter(AccessFormatter("%(client_addr)s %(request_line)s %(status_code)s"))
            access.setLevel(logging.INFO)
            access.info('%s - "%s %s HTTP/%s" %d', "1.2.3.4:5", "GET", f"/approve/{RUN}", "1.1", 200)
        text = out.getvalue()
        for secret in (KEY, PASSWORD, "wxyz", "tok.abcdefgh", RUN, RUN[:12]):
            self.assertNotIn(secret, text)
        self.assertEqual(text.count("ordinary line 3 of ten"), 3)
        self.assertIn("ValueError: bad key [hidden]", text)
        self.assertIn(f"GET /approve/{RUN[:6]}... HTTP/1.1", text)


if __name__ == "__main__":
    unittest.main()
