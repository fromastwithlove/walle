import re
import shutil
import subprocess
from pathlib import Path

import pytest

from walle.cli import MANUAL

SRC = Path(MANUAL).parents[1]
INTERNAL = {"WALLE_LOOKS", "WALLE_BIN", "WALLE_HOOKS"}


def test_manual_has_every_setting_the_code_reads():
    read = {m for f in SRC.glob("*.py") for m in re.findall(r"WALLE_[A-Z_]+", f.read_text())} - INTERNAL
    missing = sorted(v for v in read if v not in MANUAL.read_text())
    assert not missing


@pytest.mark.skipif(not shutil.which("mandoc"), reason="needs mandoc")
def test_manual_has_no_mdoc_errors():
    out = subprocess.run(["mandoc", "-T", "lint", "-W", "warning", str(MANUAL)], capture_output=True, text=True)
    assert out.stdout + out.stderr == ""
