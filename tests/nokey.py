"""No test may reach the Anthropic API nor the support mailbox, nor open the control room, whatever this machine holds: importing this module
takes the key, the password and the owner's secret away. ``awake`` gives a test a Merle that is on, with a key that is worth nothing."""
import os
import tempfile
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

ADMIN = {"BEMESH_COMPUTE_ENABLED": "1", "BEMESH_COMPUTE_ADMIN_SECRET": "a" * 43}      # a control room, for the tests that need one

os.environ["MESHINSIGHT_ANTHROPIC_KEY_FILE"] = os.environ["MESHINSIGHT_MAIL_PASSWORD_FILE"] = os.environ["MESHINSIGHT_PHONE_KEY_FILE"] = os.devnull
for name in ("ANTHROPIC_API_KEY", *ADMIN):
    os.environ.pop(name, None)


@contextmanager
def awake():
    """As on a server with the key file and the ``anthropic`` package."""
    with tempfile.TemporaryDirectory() as folder:
        file = Path(folder) / "anthropic.key"
        file.write_text("not-a-key", encoding="utf-8")
        with mock.patch.dict(os.environ, MESHINSIGHT_ANTHROPIC_KEY_FILE=str(file)), mock.patch("meshinsight.assistant.installed", return_value=True):
            yield
