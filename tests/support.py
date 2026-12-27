"""What the tests share: a private BLU_ROOT and BLU_RUN for each test."""

import os
import shutil
import tempfile
import unittest
from pathlib import Path


class Sandboxed(unittest.TestCase):
    """Every test gets its own Blu state and sockets (short paths: a Unix socket path must be under 108 bytes)."""

    def setUp(self):
        super().setUp()
        self.tmp = Path(tempfile.mkdtemp(prefix="blu-"))
        self._env = {k: os.environ.get(k) for k in ("BLU_ROOT", "BLU_RUN", "BLU_MODELS")}
        os.environ["BLU_ROOT"] = str(self.tmp / "root")
        os.environ["BLU_RUN"] = str(self.tmp / "run")
        os.environ["BLU_MODELS"] = str(self.tmp / "models")
        from blu import paths
        paths.ensure_room()

    def tearDown(self):
        for key, value in self._env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        shutil.rmtree(self.tmp, ignore_errors=True)
        super().tearDown()
