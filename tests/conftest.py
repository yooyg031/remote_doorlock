import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


@pytest.fixture(scope="session")
def sim_binary():
    r = subprocess.run(["make", "-C", str(ROOT / "firmware"), "sim"], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return ROOT / "firmware" / "build" / "rdl_sim"


@pytest.fixture()
def sim(sim_binary, tmp_path):
    link = str(tmp_path / "rdl-uno")
    p = subprocess.Popen([str(sim_binary), "--link", link], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL, text=True, bufsize=1)
    line = p.stdout.readline()
    assert line.startswith("RDL_SIM_PORT="), line
    for _ in range(50):
        if os.path.exists(link):
            break
        time.sleep(0.02)

    class Sim:
        port = link
        pid = p.pid

        @staticmethod
        def send(cmd: str) -> None:
            p.stdin.write(cmd + "\n")
            p.stdin.flush()

    yield Sim
    p.kill()
    p.wait()
