# Copyright (c) 2026 Elpool95
# SPDX-License-Identifier: MIT

"""Persistenza JSON atomica/thread-safe e helper unificati per privilegi/elevazione UAC."""

import ctypes
import json
import os
import subprocess
import tempfile
import threading

from config.settings import NO_WINDOW

_FILE_LOCK = threading.Lock()


def carica_json_file(path: str) -> dict:
    """Carica un dizionario JSON da disco restituendo {} se assente o corrotto."""
    if not path:
        return {}
    try:
        if os.path.isfile(path):
            with open(path, "r", encoding="utf-8") as f:
                dati = json.load(f)
                if isinstance(dati, dict):
                    return dati
    except Exception:
        pass
    return {}


def rimuovi_file_sicuro(path: str) -> None:
    """Rimuove un file di stato in modo thread-safe ignorando errori se assente."""
    if not path:
        return
    with _FILE_LOCK:
        try:
            if os.path.isfile(path):
                os.remove(path)
        except Exception:
            pass


def salva_json_file(path: str, dati: dict, rimuovi_se_vuoto: bool = False) -> None:
    """Salva un dizionario JSON in modo atomico (file temporaneo + os.replace) sotto lock."""
    if not path:
        return
    if rimuovi_se_vuoto and not dati:
        rimuovi_file_sicuro(path)
        return
    with _FILE_LOCK:
        tmp_path: str | None = None
        try:
            parent = os.path.dirname(os.path.abspath(path))
            os.makedirs(parent, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=parent,
                prefix=".tmp_state_",
                suffix=".json",
                delete=False,
            ) as tmp:
                tmp_path = tmp.name
                json.dump(dati, tmp, ensure_ascii=False, indent=2)
                tmp.flush()
            os.replace(tmp_path, path)
            tmp_path = None
        except Exception:
            pass
        finally:
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass


def e_amministratore() -> bool:
    """Verifica se il processo corrente dispone di privilegi di Amministratore su Windows."""
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def esegui_comando_elevato(
    eseguibile: str,
    argomenti: list[str],
    parametri_uac: str,
    cwd: str | None = None,
    timeout: int = 30,
    is_admin_fn=None,
) -> tuple[bool, bool, str]:
    """Esegue un comando elevato: diretto via subprocess (zero UAC) se Admin, altrimenti via UAC runas.

    Restituisce (successo, usato_uac, dettaglio).
    """
    admin_check = is_admin_fn if callable(is_admin_fn) else e_amministratore
    if admin_check():
        res = subprocess.run(
            [eseguibile, *argomenti],
            capture_output=True,
            text=True,
            encoding="cp850",
            errors="ignore",
            timeout=timeout,
            cwd=cwd,
            creationflags=NO_WINDOW,
        )
        dettaglio = (res.stderr or res.stdout or "").strip()
        return res.returncode == 0, False, dettaglio

    ret = ctypes.windll.shell32.ShellExecuteW(None, "runas", eseguibile, parametri_uac, cwd, 0)
    return ret > 32, True, "" if ret > 32 else "annullato"
