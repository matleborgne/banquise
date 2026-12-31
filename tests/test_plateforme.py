import os
import subprocess
import sys

from banquise.plateforme import octets_lus, vivant


def test_processus():
    p = subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE)
    assert vivant(p.pid) and vivant(str(os.getpid()))
    p.communicate(b"\n")
    assert not vivant(p.pid)
    assert octets_lus(os.getpid()) > 0
