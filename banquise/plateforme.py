"""Ce que Linux dit dans /proc, et comment Windows le dit."""

from __future__ import annotations

import os
import sys

WINDOWS = sys.platform == "win32"

if WINDOWS:
    import ctypes
    from ctypes import wintypes

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _k32.OpenProcess.restype = wintypes.HANDLE
    _k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    _k32.CloseHandle.argtypes = [wintypes.HANDLE]
    _k32.GetProcessIoCounters.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
    _INFOS, _ATTENDRE = 0x1000, 0x100000  # PROCESS_QUERY_LIMITED_INFORMATION, SYNCHRONIZE

    def vivant(pid) -> bool:
        p = _k32.OpenProcess(_ATTENDRE, False, int(pid))
        if not p:
            return ctypes.get_last_error() == 5  # refusé : il existe, mais appartient à un autre
        try:
            return _k32.WaitForSingleObject(p, 0) != 0
        finally:
            _k32.CloseHandle(p)

    def octets_lus(pid) -> int:
        p = _k32.OpenProcess(_INFOS, False, int(pid))
        if not p:
            return 0
        try:
            compteurs = (ctypes.c_ulonglong * 6)()  # lectures, écritures, autres, puis les octets de chacun
            return compteurs[3] if _k32.GetProcessIoCounters(p, compteurs) else 0
        finally:
            _k32.CloseHandle(p)

else:

    def vivant(pid) -> bool:
        return os.path.exists(f"/proc/{pid}")

    def octets_lus(pid) -> int:
        with open(f"/proc/{pid}/io") as f:
            return int(f.readline().split()[1])


def chemin_simple(chemin: str) -> str:
    """Sous Windows, C:/dossier/fichier : Python l'accepte et le script reste lisible."""
    return chemin.replace("\\", "/") if WINDOWS else chemin
