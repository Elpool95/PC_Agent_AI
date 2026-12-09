# Copyright (c) 2026 Elpool95
# SPDX-License-Identifier: MIT

"""Persistenza JSON atomica/thread-safe e helper unificati per privilegi/elevazione UAC."""

import contextlib
import copy
import ctypes
import json
import os
import subprocess
import tempfile
import threading

from config.settings import NO_WINDOW

_FILE_LOCK = threading.Lock()
_TX_LOCAL = threading.local()


def _get_tx_map() -> dict[str, dict]:
    tx_map = getattr(_TX_LOCAL, "active", None)
    if tx_map is None:
        tx_map = {}
        _TX_LOCAL.active = tx_map
    return tx_map


def _scrivi_atomico_unlocked(path: str, dati: dict) -> None:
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


@contextlib.contextmanager
def transazione_json(path: str):
    """Accorpa letture e scritture sullo stesso file JSON in un'unica scrittura atomica finale."""
    if not path:
        yield
        return
    key = os.path.abspath(path)
    tx_map = _get_tx_map()
    if key in tx_map:
        tx_map[key]["depth"] += 1
        nested = True
    else:
        tx_map[key] = {
            "data": carica_json_file(path),
            "dirty": False,
            "remove_if_empty": False,
            "depth": 1,
        }
        nested = False
    try:
        yield
    finally:
        tx = tx_map.get(key)
        if tx is not None:
            tx["depth"] -= 1
            if not nested and tx["depth"] <= 0:
                tx_map.pop(key, None)
                if tx["dirty"]:
                    if tx["remove_if_empty"] and not tx["data"]:
                        rimuovi_file_sicuro(path)
                    else:
                        with _FILE_LOCK:
                            _scrivi_atomico_unlocked(path, tx["data"])


def carica_json_file(path: str) -> dict:
    """Carica un dizionario JSON da disco restituendo {} se assente o corrotto."""
    if not path:
        return {}
    tx = _get_tx_map().get(os.path.abspath(path))
    if tx is not None:
        return copy.deepcopy(tx["data"])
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
    tx = _get_tx_map().get(os.path.abspath(path))
    if tx is not None:
        tx["data"] = {}
        tx["dirty"] = True
        tx["remove_if_empty"] = True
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
    tx = _get_tx_map().get(os.path.abspath(path))
    if tx is not None:
        tx["data"] = copy.deepcopy(dati)
        tx["dirty"] = True
        tx["remove_if_empty"] = tx["remove_if_empty"] or bool(rimuovi_se_vuoto)
        return
    if rimuovi_se_vuoto and not dati:
        rimuovi_file_sicuro(path)
        return
    with _FILE_LOCK:
        _scrivi_atomico_unlocked(path, dati)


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
