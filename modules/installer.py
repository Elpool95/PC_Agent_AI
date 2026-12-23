# Copyright (c) 2026 Elpool95
# SPDX-License-Identifier: MIT

"""Installer grafico e CLI per PC Agent AI con verifica/download automatico di LibreHardwareMonitor."""

import base64
import csv
import ctypes
import html
import io
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
from tkinter import scrolledtext, ttk
import urllib.error
import urllib.parse
import urllib.request
import winreg
import zipfile

try:
    import psutil
except ImportError:
    psutil = None

from config.settings import APP_VERSION, BASE_DIR, NO_WINDOW
from modules import state_store

LHM_GITHUB_API_LATEST = (
    "https://api.github.com/repos/LibreHardwareMonitor/LibreHardwareMonitor/releases/latest"
)
LHM_TRUSTED_HOSTS = frozenset({
    "api.github.com",
    "github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
})
LHM_LOCAL_REL_DIR = os.path.join("tools", "LibreHardwareMonitor")
LHM_AUTOSTART_TASK_NAME = "PC_Agent_AI_LHM_AutoStart"
LHM_KNOWN_TASK_NAMES = (LHM_AUTOSTART_TASK_NAME, "LibreHardwareMonitor_Auto")
LHM_DEFAULT_SETTINGS = (
    ("startMinMenuItem", "true"),
    ("minTrayMenuItem", "true"),
    ("minCloseMenuItem", "true"),
    ("runWebServerMenuItem", "true"),
    ("listenerIp", "127.0.0.1"),
    ("listenerPort", "8085"),
    ("cpuMenuItem", "true"),
    ("mainboardMenuItem", "true"),
    ("hddMenuItem", "true"),
    ("throttleAtaUpdateMenuItem", "true"),
    ("ramMenuItem", "false"),
    ("gpuMenuItem", "false"),
    ("nicMenuItem", "false"),
    ("fanControllerMenuItem", "false"),
    ("psuMenuItem", "false"),
    ("batteryMenuItem", "false"),
    ("powerMonitorMenuItem", "false"),
)
HTTP_TIMEOUT_SEC = 15
LHM_DOWNLOAD_TIMEOUT_SEC = 60
LHM_MAX_DOWNLOAD_BYTES = 100 * 1024 * 1024  # 100 MB

PYTHON_RELEASES_API = (
    "https://www.python.org/api/v2/downloads/release/"
    "?is_published=true&pre_release=false&version=3"
)
PYTHON_DOWNLOADS_PAGE = "https://www.python.org/downloads/windows/"
PYTHON_TRUSTED_HOSTS = frozenset({"www.python.org"})
DOTNET_TRUSTED_HOSTS = frozenset({"builds.dotnet.microsoft.com", "dotnetcli.azureedge.net"})
PYTHON_MIN_VERSION = (3, 10, 0)
_PYTHON_REL_NAME_RE = re.compile(r"^Python (\d+\.\d+\.\d+)$")
_PYTHON_VER_RE = re.compile(r"(\d+)\.(\d+)\.(\d+)")
_PYTHON_SLUG_RE = re.compile(r"^[a-z0-9-]+$")

INSTALL_STEPS = [
    ("venv", "Creazione ambiente virtuale (.venv)"),
    ("deps", "Installazione dipendenze (requirements.txt)"),
    ("lhm", "Verifica / download LibreHardwareMonitor"),
    ("env", "Configurazione file config\\.env"),
    ("shortcut", "Creazione collegamento sul Desktop"),
]


def _is_trusted_https_url(url: str) -> bool:
    """Verifica che l'URL usi HTTPS e punti a un host GitHub affidabile."""
    if not isinstance(url, str) or not url.strip():
        return False
    try:
        parsed = urllib.parse.urlparse(url.strip())
    except ValueError:
        return False
    host = (parsed.hostname or "").lower()
    return parsed.scheme == "https" and host in LHM_TRUSTED_HOSTS


def _parse_version_tuple(ver_str: str) -> tuple[int, int, int] | None:
    """Estrae una tupla semantica (major, minor, patch) da una stringa versione Python."""
    m = _PYTHON_VER_RE.search(str(ver_str or ""))
    if not m:
        return None
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


def _is_trusted_python_url(url: str) -> bool:
    """Verifica che l'URL usi HTTPS e punti esclusivamente al dominio ufficiale python.org."""
    if not isinstance(url, str) or not url.strip():
        return False
    try:
        parsed = urllib.parse.urlparse(url.strip())
    except ValueError:
        return False
    host = (parsed.hostname or "").lower()
    return parsed.scheme == "https" and host in PYTHON_TRUSTED_HOSTS


def _python_installer_suffix() -> str:
    """Restituisce il suffisso installer ufficiale di Python per l'architettura Windows corrente."""
    arch = os.environ.get("PROCESSOR_ARCHITECTURE", "").strip().upper()
    return "-arm64.exe" if arch == "ARM64" else "-amd64.exe"


def _seleziona_release_python(dati: list) -> tuple[tuple[int, int, int], str, dict] | None:
    """Seleziona l'ultima release stabile Python 3 dall'elenco JSON restituito da python.org."""
    candidati: list[tuple[tuple[int, int, int], str, dict]] = []
    for item in dati:
        if not isinstance(item, dict) or not item.get("is_published") or item.get("pre_release"):
            continue
        m = _PYTHON_REL_NAME_RE.fullmatch(str(item.get("name") or "").strip())
        if not m:
            continue
        ver_str = m.group(1)
        tupla = _parse_version_tuple(ver_str)
        if tupla:
            candidati.append((tupla, ver_str, item))
    if not candidati:
        return None
    latest_flags = [c for c in candidati if c[2].get("is_latest")]
    pool = latest_flags or candidati
    return max(pool, key=lambda c: c[0])


def ottieni_ultima_versione_python(timeout: int = 8) -> dict | None:
    """Interroga python.org per ottenere l'ultima release stabile di Python 3 e il relativo installer Windows."""
    if not _is_trusted_python_url(PYTHON_RELEASES_API):
        return None
    try:
        req = urllib.request.Request(
            PYTHON_RELEASES_API,
            headers={"User-Agent": f"PC_Agent_AI/{APP_VERSION}"},
        )
        # URL verificato contro allowlist HTTPS PYTHON_TRUSTED_HOSTS (www.python.org)
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # nosec B310
            dati = json.loads(resp.read(2 * 1024 * 1024).decode("utf-8", errors="ignore"))
    except Exception:
        return None

    if not isinstance(dati, list):
        return None
    scelta = _seleziona_release_python(dati)
    if not scelta:
        return None

    tupla, ver_str, item = scelta
    installer_url = f"https://www.python.org/ftp/python/{ver_str}/python-{ver_str}{_python_installer_suffix()}"
    slug = str(item.get("slug") or "").strip().lower()
    pagina_url = (
        f"https://www.python.org/downloads/release/{slug}/"
        if _PYTHON_SLUG_RE.fullmatch(slug)
        else PYTHON_DOWNLOADS_PAGE
    )
    if not (_is_trusted_python_url(installer_url) and _is_trusted_python_url(pagina_url)):
        return None

    return {
        "versione": ver_str,
        "tupla": tupla,
        "installer_url": installer_url,
        "pagina_url": pagina_url,
    }


def verifica_aggiornamento_python(
    versione_corrente: tuple[int, int, int] | None = None,
    timeout: int = 6,
) -> dict:
    """Confronta la versione Python in uso con l'ultima stabile disponibile su python.org."""
    if versione_corrente is not None:
        curr = (int(versione_corrente[0]), int(versione_corrente[1]), int(versione_corrente[2]))
    else:
        curr = (int(sys.version_info[0]), int(sys.version_info[1]), int(sys.version_info[2]))
    curr_str = f"{curr[0]}.{curr[1]}.{curr[2]}"

    latest = ottieni_ultima_versione_python(timeout=timeout)
    if not latest:
        return {
            "controllato": False,
            "aggiornamento_disponibile": False,
            "versione_corrente": curr_str,
            "ultima_versione": None,
            "installer_url": "",
            "pagina_url": PYTHON_DOWNLOADS_PAGE,
        }

    return {
        "controllato": True,
        "aggiornamento_disponibile": latest["tupla"] > curr,
        "versione_corrente": curr_str,
        "ultima_versione": latest["versione"],
        "installer_url": latest["installer_url"],
        "pagina_url": latest["pagina_url"],
    }


def scarica_e_avvia_installer_python(
    installer_url: str,
    versione: str = "",
    log_cb=None,
    attendi: bool = False,
) -> tuple[bool, str]:
    """Scarica in sicurezza l'installer ufficiale di Python da python.org e lo avvia con PrependPath=1."""
    url_clean = str(installer_url or "").strip()
    if not (_is_trusted_python_url(url_clean) and url_clean.lower().endswith(".exe")):
        return False, "URL installer Python non valido o host non affidabile."

    ver_clean = str(versione or "").strip()
    ver_safe = ver_clean if re.fullmatch(r"\d+(?:\.\d+){1,2}", ver_clean) else "latest"
    dest_path = os.path.join(tempfile.gettempdir(), f"python-{ver_safe}-installer.exe")

    try:
        if log_cb:
            log_cb(f"Download installer ufficiale Python {ver_safe}...")
        req = urllib.request.Request(url_clean, headers={"User-Agent": f"PC_Agent_AI/{APP_VERSION}"})
        # URL verificato contro allowlist HTTPS PYTHON_TRUSTED_HOSTS (www.python.org)
        with urllib.request.urlopen(req, timeout=LHM_DOWNLOAD_TIMEOUT_SEC) as resp:  # nosec B310
            cl_raw = resp.headers.get("Content-Length") if hasattr(resp, "headers") and resp.headers else None
            if cl_raw and str(cl_raw).isdigit() and int(cl_raw) > LHM_MAX_DOWNLOAD_BYTES:
                return False, "Installer Python troppo grande (> 100 MB): download bloccato per sicurezza."
            scaricati = 0
            with open(dest_path, "wb") as out_f:
                while True:
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    scaricati += len(chunk)
                    if scaricati > LHM_MAX_DOWNLOAD_BYTES:
                        raise ValueError("Installer Python oltre il limite di sicurezza (100 MB).")
                    out_f.write(chunk)
    except Exception as exc:
        try:
            if os.path.isfile(dest_path):
                os.remove(dest_path)
        except Exception:
            pass
        return False, f"Errore durante il download di Python {ver_safe}: {exc}"

    cmd = [
        dest_path,
        "/passive",
        "PrependPath=1",
        "Include_pip=1",
        "Include_tcltk=1",
        "Include_test=0",
    ]
    if not attendi:
        try:
            subprocess.Popen(cmd)
        except Exception as exc:
            return False, f"Download completato ma avvio installer Python fallito: {exc}"
        return (
            True,
            f"Installer ufficiale Python {ver_safe} scaricato e avviato (con 'Add Python to PATH') ●.",
        )

    try:
        if log_cb:
            log_cb(f"Installazione di Python {ver_safe} in corso...")
        res = subprocess.run(cmd, timeout=600)
        if res.returncode != 0:
            return False, f"Installazione Python {ver_safe} annullata o fallita (codice {res.returncode})."
        return True, f"Python {ver_safe} installato con successo ●."
    except Exception as exc:
        return False, f"Errore durante l'installazione di Python {ver_safe}: {exc}"
    finally:
        try:
            if os.path.isfile(dest_path):
                os.remove(dest_path)
        except Exception:
            pass


def _e_dentro_venv(exe_path: str, base_dir: str = BASE_DIR) -> bool:
    """Verifica se un eseguibile risiede in .venv o in qualsiasi cartella .venv* del progetto."""
    if not exe_path:
        return False
    try:
        base_norm = os.path.normcase(os.path.abspath(base_dir))
        exe_norm = os.path.normcase(os.path.abspath(exe_path))
        rel = os.path.relpath(exe_norm, base_norm)
        if rel == ".." or rel.startswith(".." + os.sep):
            return False
        primo_seg = rel.split(os.sep, 1)[0]
        return primo_seg.startswith(".venv")
    except Exception:
        return False


def _versione_pyvenv_cfg(base_dir: str = BASE_DIR) -> tuple[int, int, int] | None:
    """Legge la versione Python usata per creare .venv da pyvenv.cfg (se presente)."""
    cfg_path = os.path.join(base_dir, ".venv", "pyvenv.cfg")
    if not os.path.isfile(cfg_path):
        return None
    try:
        with open(cfg_path, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                key, _, val = line.partition("=")
                if key.strip().lower() == "version":
                    return _parse_version_tuple(val.strip())
    except Exception:
        pass
    return None


def _versione_eseguibile_python(py_exe: str) -> tuple[int, int, int] | None:
    """Interroga un eseguibile Python restituendo (major, minor, patch) oppure None."""
    if not py_exe or not os.path.isfile(py_exe) or "windowsapps" in py_exe.lower():
        return None
    try:
        res = subprocess.run(
            [py_exe, "-c", "import sys; print(f'{sys.version_info[0]}.{sys.version_info[1]}.{sys.version_info[2]}')"],
            capture_output=True,
            text=True,
            timeout=5,
            creationflags=NO_WINDOW,
        )
        if res.returncode == 0:
            return _parse_version_tuple((res.stdout or "").strip())
    except Exception:
        pass
    return None


def _candidati_python_registry() -> list[str]:
    """Raccoglie i percorsi python.exe registrati sotto Software\\Python\\PythonCore nel Registro Windows."""
    trovati: list[str] = []
    sub_base = r"SOFTWARE\Python\PythonCore"
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, sub_base, 0, winreg.KEY_READ) as core_key:
                idx = 0
                while True:
                    try:
                        tag = winreg.EnumKey(core_key, idx)
                        idx += 1
                    except OSError:
                        break
                    try:
                        with winreg.OpenKey(core_key, rf"{tag}\InstallPath", 0, winreg.KEY_READ) as ip_key:
                            exe_val = ""
                            try:
                                exe_val = str(winreg.QueryValueEx(ip_key, "ExecutablePath")[0]).strip()
                            except OSError:
                                pass
                            if not exe_val:
                                try:
                                    dir_val = str(winreg.QueryValueEx(ip_key, "")[0]).strip()
                                    if dir_val:
                                        exe_val = os.path.join(dir_val, "python.exe")
                                except OSError:
                                    pass
                            if exe_val and exe_val not in trovati:
                                trovati.append(exe_val)
                    except OSError:
                        continue
        except OSError:
            continue
    return trovati


def _candidati_python_filesystem() -> list[str]:
    """Raccoglie i percorsi standard python.exe su Windows fuori da WindowsApps."""
    roots = [
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Python"),
        r"C:\Program Files",
        r"C:\\",
    ]
    trovati: list[str] = []
    for root in roots:
        if not root or not os.path.isdir(root):
            continue
        try:
            for entry in os.listdir(root):
                if entry.lower().startswith("python3"):
                    cand = os.path.join(root, entry, "python.exe")
                    if cand not in trovati:
                        trovati.append(cand)
        except OSError:
            continue
    path_py = shutil.which("python")
    if path_py and path_py not in trovati:
        trovati.append(path_py)
    return trovati


def trova_python_installato(
    versione_min: tuple[int, int, int] | None = None,
    base_dir: str = BASE_DIR,
) -> str | None:
    """Trova il python.exe di sistema con versione più alta >= versione_min (escludendo .venv)."""
    soglia = max(PYTHON_MIN_VERSION, tuple(versione_min[:3])) if versione_min else PYTHON_MIN_VERSION
    visti: set[str] = set()
    migliore: tuple[tuple[int, int, int], str] | None = None

    for cand in [*_candidati_python_registry(), *_candidati_python_filesystem()]:
        if not cand or not os.path.isfile(cand) or _e_dentro_venv(cand, base_dir):
            continue
        norm = os.path.normcase(os.path.abspath(cand))
        if norm in visti:
            continue
        visti.add(norm)
        ver = _versione_eseguibile_python(cand)
        if ver and ver >= soglia and (migliore is None or ver > migliore[0]):
            migliore = (ver, os.path.abspath(cand))

    return migliore[1] if migliore else None


def _lhm_web_server_attivo() -> bool:
    """Verifica se il Web Server locale di LibreHardwareMonitor risponde su localhost:8085."""
    try:
        # URL locale fisso http://localhost:8085/data.json (nessun input utente)
        with urllib.request.urlopen("http://localhost:8085/data.json", timeout=0.5) as resp:  # nosec B310
            return getattr(resp, "status", 200) == 200
    except Exception:
        return False


def _lhm_processo_attivo() -> bool:
    """Verifica se LibreHardwareMonitor.exe è già in esecuzione (via psutil veloce o fallback tasklist)."""
    if psutil is not None and getattr(subprocess.run, "__module__", "") == "subprocess":
        try:
            for p in psutil.process_iter(["name"]):
                if (p.info.get("name") or "").lower() == "librehardwaremonitor.exe":
                    return True
            return False
        except Exception:
            pass
    try:
        res = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq LibreHardwareMonitor.exe", "/NH"],
            capture_output=True,
            text=True,
            encoding="cp850",
            errors="ignore",
            timeout=5,
            creationflags=NO_WINDOW,
        )
        return "librehardwaremonitor.exe" in (res.stdout or "").lower()
    except Exception:
        return False


def trova_libre_hardware_monitor(base_dir: str = BASE_DIR) -> str | None:
    """Cerca LibreHardwareMonitor già installato o in esecuzione sul sistema.

    Restituisce il percorso dell'eseguibile trovato (o un'indicazione di esecuzione attiva),
    oppure None se non presente.
    """
    candidati = [
        os.path.join(base_dir, LHM_LOCAL_REL_DIR, "LibreHardwareMonitor.exe"),
    ]
    for env_var, sub in (
        ("ProgramFiles", ("LibreHardwareMonitor", "LibreHardwareMonitor.exe")),
        ("ProgramFiles(x86)", ("LibreHardwareMonitor", "LibreHardwareMonitor.exe")),
        ("LOCALAPPDATA", ("LibreHardwareMonitor", "LibreHardwareMonitor.exe")),
        ("LOCALAPPDATA", ("Programs", "LibreHardwareMonitor", "LibreHardwareMonitor.exe")),
    ):
        root_dir = os.environ.get(env_var, "").strip()
        if root_dir:
            candidati.append(os.path.join(root_dir, *sub))

    sys_drive = os.environ.get("SystemDrive", "C:").rstrip("\\/") + os.sep
    candidati.append(os.path.join(sys_drive, "LibreHardwareMonitor", "LibreHardwareMonitor.exe"))

    for path in candidati:
        if path and os.path.isfile(path):
            return path

    in_path = shutil.which("LibreHardwareMonitor.exe")
    if in_path:
        return in_path

    if _lhm_web_server_attivo():
        return "http://localhost:8085 (già attivo)"

    if _lhm_processo_attivo():
        return "LibreHardwareMonitor.exe (in esecuzione)"

    return None


def _estrai_zip_sicuro(zip_path: str, dest_dir: str) -> None:
    """Estrae un archivio ZIP impedendo attacchi Zip Slip e zip bomb."""
    os.makedirs(dest_dir, exist_ok=True)
    dest_real = os.path.realpath(dest_dir)
    total_size = 0

    with zipfile.ZipFile(zip_path, "r") as zf:
        for member in zf.infolist():
            total_size += max(0, member.file_size)
            if total_size > LHM_MAX_DOWNLOAD_BYTES:
                raise ValueError("Archivio ZIP supera il limite di sicurezza consentito.")
            target_path = os.path.realpath(os.path.join(dest_real, member.filename))
            if target_path != dest_real and not target_path.startswith(dest_real + os.sep):
                raise ValueError(f"Percorso non sicuro rilevato nell'archivio ZIP: {member.filename}")
        zf.extractall(dest_real)


def _seleziona_asset_lhm_zip(release_data: dict) -> tuple[str | None, str]:
    """Estrae URL del pacchetto ZIP e tag versione dal JSON GitHub Releases di LHM."""
    tag = str(release_data.get("tag_name") or "latest")
    assets = release_data.get("assets") or []
    fallback_zip = None
    for asset in assets:
        if not isinstance(asset, dict):
            continue
        name = str(asset.get("name") or "")
        url = str(asset.get("browser_download_url") or "")
        name_low = name.lower()
        if not name_low.endswith(".zip") or not _is_trusted_https_url(url):
            continue
        if "librehardwaremonitor" in name_low and "symbol" not in name_low:
            return url, tag
        if fallback_zip is None:
            fallback_zip = url
    return fallback_zip, tag


def _trova_eseguibile_in_cartella(dest_dir: str, nome_exe: str = "LibreHardwareMonitor.exe") -> str | None:
    """Trova un eseguibile nella cartella di destinazione (anche in eventuali sottocartelle)."""
    target_low = nome_exe.lower()
    for root, _dirs, files in os.walk(dest_dir):
        for fname in files:
            if fname.lower() == target_low:
                return os.path.join(root, fname)
    return None


def scarica_libre_hardware_monitor(
    dest_dir: str | None = None,
    on_progress=None,
) -> dict:
    """Scarica l'ultima release ufficiale di LibreHardwareMonitor da GitHub e la estrae in dest_dir."""
    target_dir = dest_dir or os.path.join(BASE_DIR, LHM_LOCAL_REL_DIR)
    if not _is_trusted_https_url(LHM_GITHUB_API_LATEST):
        return {"ok": False, "path": None, "version": None, "messaggio": "Endpoint API non valido."}

    headers = {
        "User-Agent": f"PC-Agent-AI-Installer/{APP_VERSION}",
        "Accept": "application/vnd.github+json",
    }

    try:
        req = urllib.request.Request(LHM_GITHUB_API_LATEST, headers=headers)
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_SEC) as resp:  # nosec B310
            release_data = json.loads(resp.read().decode("utf-8", errors="replace"))
    except Exception as exc:
        return {
            "ok": False,
            "path": None,
            "version": None,
            "messaggio": f"Impossibile interrogare GitHub per LibreHardwareMonitor: {exc}",
        }

    download_url, version = _seleziona_asset_lhm_zip(release_data)
    if not download_url or not _is_trusted_https_url(download_url):
        return {
            "ok": False,
            "path": None,
            "version": version,
            "messaggio": "Nessun archivio ZIP valido trovato nella release di LibreHardwareMonitor.",
        }

    try:
        with tempfile.TemporaryDirectory(prefix="lhm_dl_") as tmp_dir:
            zip_path = os.path.join(tmp_dir, "LibreHardwareMonitor.zip")
            dl_req = urllib.request.Request(download_url, headers={"User-Agent": headers["User-Agent"]})
            with urllib.request.urlopen(dl_req, timeout=LHM_DOWNLOAD_TIMEOUT_SEC) as resp:  # nosec B310
                final_url = resp.geturl()
                if final_url and not _is_trusted_https_url(final_url):
                    return {
                        "ok": False,
                        "path": None,
                        "version": version,
                        "messaggio": "Redirect verso dominio non attendibile bloccato.",
                    }
                total_header = resp.headers.get("Content-Length")
                total_bytes = int(total_header) if (total_header and total_header.isdigit()) else 0
                downloaded = 0
                with open(zip_path, "wb") as out_f:
                    while True:
                        chunk = resp.read(65536)
                        if not chunk:
                            break
                        downloaded += len(chunk)
                        if downloaded > LHM_MAX_DOWNLOAD_BYTES:
                            raise ValueError("Download interrotto: file troppo grande.")
                        out_f.write(chunk)
                        if on_progress and total_bytes > 0:
                            pct = min(100, int(downloaded * 100 / total_bytes))
                            on_progress(pct)

            if on_progress:
                on_progress(100)
            _estrai_zip_sicuro(zip_path, target_dir)

        exe_path = _trova_eseguibile_in_cartella(target_dir)
        if not exe_path:
            return {
                "ok": False,
                "path": None,
                "version": version,
                "messaggio": "Archivio estratto ma LibreHardwareMonitor.exe non trovato.",
            }
        return {
            "ok": True,
            "path": exe_path,
            "version": version,
            "messaggio": f"LibreHardwareMonitor {version} scaricato in {exe_path}",
        }
    except Exception as exc:
        return {
            "ok": False,
            "path": None,
            "version": version,
            "messaggio": f"Errore durante il download/estrazione di LibreHardwareMonitor: {exc}",
        }


def step_crea_venv(
    base_dir: str = BASE_DIR,
    python_exe: str | None = None,
    log_cb=None,
    forza_ricreazione: bool = False,
) -> tuple[bool, str]:
    """Crea l'ambiente virtuale .venv (ricreandolo se cambia la minor version di Python)."""
    venv_dir = os.path.join(base_dir, ".venv")
    venv_python = os.path.join(venv_dir, "Scripts", "python.exe")
    py_cmd = python_exe or sys.executable

    if os.path.isfile(venv_python) and not forza_ricreazione:
        venv_ver = _versione_pyvenv_cfg(base_dir)
        mismatch = bool(venv_ver and venv_ver[:2] != tuple(sys.version_info[:2]) and not _e_dentro_venv(py_cmd, base_dir))
        if not mismatch:
            msg = "Ambiente virtuale .venv già presente."
            if log_cb:
                log_cb(msg)
            return True, msg
        if log_cb:
            log_cb(
                f"Rilevato cambio versione Python in .venv ({venv_ver[0]}.{venv_ver[1]} → "
                f"{sys.version_info[0]}.{sys.version_info[1]}): ricreazione .venv..."
            )
        _rimuovi_dir_con_retry(venv_dir, tentativi=6)
    elif os.path.isdir(venv_dir) and forza_ricreazione:
        _rimuovi_dir_con_retry(venv_dir, tentativi=6)

    if log_cb:
        log_cb(f"Creazione ambiente virtuale con {py_cmd}...")
    try:
        res = subprocess.run(
            [py_cmd, "-m", "venv", venv_dir],
            capture_output=True,
            text=True,
            timeout=120,
            creationflags=NO_WINDOW,
        )
        if res.returncode != 0:
            err = (res.stderr or res.stdout or "errore sconosciuto").strip()
            return False, f"Impossibile creare .venv: {err}"
        return True, "Ambiente virtuale .venv creato con successo."
    except Exception as exc:
        return False, f"Errore creazione .venv: {exc}"


def step_installa_dipendenze(base_dir: str = BASE_DIR, log_cb=None) -> tuple[bool, str]:
    """Aggiorna pip e installa le dipendenze da requirements.txt nel .venv."""
    venv_python = os.path.join(base_dir, ".venv", "Scripts", "python.exe")
    req_file = os.path.join(base_dir, "requirements.txt")
    if not os.path.isfile(venv_python):
        return False, "Interprete .venv\\Scripts\\python.exe non trovato."
    if not os.path.isfile(req_file):
        return False, "File requirements.txt non trovato."

    try:
        if log_cb:
            log_cb("Aggiornamento pip in corso...")
        subprocess.run(
            [venv_python, "-m", "pip", "install", "--upgrade", "pip"],
            capture_output=True,
            text=True,
            timeout=180,
            creationflags=NO_WINDOW,
        )

        if log_cb:
            log_cb("Installazione pacchetti da requirements.txt...")
        res = subprocess.run(
            [venv_python, "-m", "pip", "install", "-r", req_file],
            capture_output=True,
            text=True,
            timeout=300,
            creationflags=NO_WINDOW,
        )
        if res.returncode != 0:
            err = (res.stderr or res.stdout or "errore pip").strip()
            return False, f"Errore installazione dipendenze: {err[:300]}"
        return True, "Dipendenze installate correttamente."
    except Exception as exc:
        return False, f"Errore durante pip install: {exc}"


def configura_lhm_config(exe_path: str) -> tuple[bool, str]:
    """Crea o aggiorna LibreHardwareMonitor.config con Web Server su 127.0.0.1:8085 e avvio minimizzato."""
    if not exe_path or not isinstance(exe_path, str):
        return False, "Percorso eseguibile LibreHardwareMonitor non valido."
    lhm_dir = os.path.dirname(os.path.abspath(exe_path))
    if not os.path.isdir(lhm_dir):
        return False, f"Cartella LibreHardwareMonitor non trovata: {lhm_dir}"

    config_path = os.path.join(lhm_dir, "LibreHardwareMonitor.config")
    default_xml = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        "<configuration>\n"
        "  <appSettings>\n"
        + "".join(f'    <add key="{k}" value="{v}" />\n' for k, v in LHM_DEFAULT_SETTINGS)
        + "  </appSettings>\n"
        "</configuration>\n"
    )
    try:
        if os.path.isfile(config_path):
            with open(config_path, "r", encoding="utf-8", errors="ignore") as f:
                content = f.read()
            if "</appSettings>" in content:
                updated = content
                for key, val in LHM_DEFAULT_SETTINGS:
                    pattern = rf'<add\s+key="{re.escape(key)}"\s+value="[^"]*"\s*/?>'
                    replacement = f'<add key="{key}" value="{val}" />'
                    if re.search(pattern, updated):
                        updated = re.sub(pattern, replacement, updated, count=1)
                    else:
                        updated = updated.replace("</appSettings>", f"    {replacement}\n  </appSettings>", 1)
                with open(config_path, "w", encoding="utf-8") as f:
                    f.write(updated)
                return True, f"Configurazione LHM aggiornata (127.0.0.1:8085, minimizzato): {config_path}"

        with open(config_path, "w", encoding="utf-8") as f:
            f.write(default_xml)
        return True, f"Configurazione LHM creata (127.0.0.1:8085, minimizzato): {config_path}"
    except Exception as exc:
        return False, f"Impossibile configurare LibreHardwareMonitor.config: {exc}"


def _task_avvio_lhm_esiste() -> bool:
    """Verifica se l'attività pianificata Windows di avvio automatico LHM è già registrata."""
    try:
        res = subprocess.run(
            ["schtasks", "/Query", "/TN", LHM_AUTOSTART_TASK_NAME],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
            creationflags=NO_WINDOW,
        )
        return res.returncode == 0
    except Exception:
        return False


def _e_amministratore() -> bool:
    """Verifica se il processo corrente dispone di privilegi di Amministratore su Windows."""
    return state_store.e_amministratore()


def _elenca_task_lhm(solo_noti: bool = True) -> list[str]:
    """Restituisce i nomi dei task pianificati LHM (di default solo query mirata sui task noti ~50 ms)."""
    if solo_noti:
        trovati: list[str] = []
        for nome in LHM_KNOWN_TASK_NAMES:
            try:
                res = subprocess.run(
                    ["schtasks", "/Query", "/TN", nome],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=5,
                    creationflags=NO_WINDOW,
                )
                if res.returncode == 0:
                    trovati.append(nome)
            except Exception:
                pass
        return trovati

    tasks: list[str] = []
    seen: set[str] = set()
    try:
        res = subprocess.run(
            ["schtasks", "/Query", "/FO", "CSV", "/V"],
            capture_output=True,
            text=True,
            encoding="cp850",
            errors="ignore",
            timeout=10,
            creationflags=NO_WINDOW,
        )
        if res.returncode != 0 or not res.stdout:
            return []
        for row in csv.reader(io.StringIO(res.stdout)):
            if len(row) < 2:
                continue
            if any("librehardwaremonitor.exe" in col.lower() for col in row[1:]):
                nome_task = row[1].strip().lstrip("\\")
                if nome_task and nome_task not in seen:
                    seen.add(nome_task)
                    tasks.append(nome_task)
    except Exception:
        pass
    return tasks


def _query_task_xml(nome_task: str) -> str:
    """Legge la definizione XML di un task pianificato Windows (stringa vuota se non disponibile)."""
    try:
        res = subprocess.run(
            ["schtasks", "/Query", "/TN", nome_task, "/XML"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="ignore",
            timeout=10,
            creationflags=NO_WINDOW,
        )
        if res.returncode == 0 and res.stdout:
            return res.stdout
    except Exception:
        pass
    return ""


def _task_ha_trigger_avvio(nome_task: str) -> bool:
    """Verifica se l'XML del task contiene trigger di avvio automatico (LogonTrigger o BootTrigger)."""
    xml_txt = _query_task_xml(nome_task).lower()
    return "<logontrigger" in xml_txt or "<boottrigger" in xml_txt


def _estrai_exe_da_task_xml(nome_task: str) -> str | None:
    """Estrae il percorso eseguibile dal tag <Command> dell'XML di un task pianificato."""
    xml_txt = _query_task_xml(nome_task)
    if not xml_txt:
        return None
    m = re.search(r"<Command>\s*([^<]+?)\s*</Command>", xml_txt, flags=re.IGNORECASE)
    if not m:
        return None
    raw = html.unescape(m.group(1)).strip().strip('"')
    return raw if raw and os.path.isfile(raw) else None


def _conta_processi_lhm() -> int:
    """Conta quante istanze di LibreHardwareMonitor.exe risultano attualmente attive."""
    try:
        res = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq LibreHardwareMonitor.exe", "/NH"],
            capture_output=True,
            text=True,
            encoding="cp850",
            errors="ignore",
            timeout=5,
            creationflags=NO_WINDOW,
        )
        return sum(1 for line in (res.stdout or "").splitlines() if "librehardwaremonitor.exe" in line.lower())
    except Exception:
        return 0


def _ps_quote(value: str) -> str:
    """Escape singolo apice per stringhe letterali PowerShell racchiuse tra '...'."""
    return str(value).replace("'", "''")


def _crea_script_bonifica_lhm_ps(
    tasks: list[str],
    exe_target: str | None,
    avvia_dopo: bool = False,
) -> str:
    """Costruisce lo script PowerShell per rimuovere task LHM duplicati/ONLOGON e registrare il task on-demand."""
    lines = ["$ErrorActionPreference = 'SilentlyContinue'"]
    safe_tasks = [t for t in tasks if re.fullmatch(r"[A-Za-z0-9_.\- ]+", t or "")]
    for t in safe_tasks:
        t_ps = _ps_quote(t)
        lines.append(f"schtasks.exe /End /TN '{t_ps}' *> $null")
        lines.append(f"schtasks.exe /Delete /TN '{t_ps}' /F *> $null")
        lines.append(f"Unregister-ScheduledTask -TaskName '{t_ps}' -Confirm:$false -ErrorAction SilentlyContinue")
    if safe_tasks:
        lines.append("taskkill.exe /IM LibreHardwareMonitor.exe /T /F *> $null")

    if exe_target and isinstance(exe_target, str) and os.path.isfile(exe_target):
        exe_abs = os.path.abspath(exe_target)
        exe_ps = _ps_quote(exe_abs)
        work_ps = _ps_quote(os.path.dirname(exe_abs))
        task_ps = _ps_quote(LHM_AUTOSTART_TASK_NAME)
        lines.extend([
            f"$action = New-ScheduledTaskAction -Execute '{exe_ps}' -WorkingDirectory '{work_ps}'",
            "$principal = New-ScheduledTaskPrincipal -UserId ([System.Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive -RunLevel Highest",
            "$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew",
            f"Register-ScheduledTask -TaskName '{task_ps}' -Action $action -Principal $principal -Settings $settings -Force | Out-Null",
        ])
        if avvia_dopo:
            lines.append(f"Start-ScheduledTask -TaskName '{task_ps}' -ErrorAction SilentlyContinue")
    return "\n".join(lines)


def ha_task_lhm_da_bonificare() -> list[str]:
    """Restituisce i nomi dei task LHM presenti se ci sono duplicati, nomi legacy o trigger all'avvio di Windows."""
    tasks = _elenca_task_lhm(solo_noti=True)
    serve_bonifica = (
        len(tasks) > 1
        or any(t != LHM_AUTOSTART_TASK_NAME for t in tasks)
        or any(_task_ha_trigger_avvio(t) for t in tasks)
    )
    return tasks if serve_bonifica else []


def bonifica_task_lhm(
    base_dir: str = BASE_DIR,
    exe_path: str | None = None,
    consenti_uac: bool = False,
) -> tuple[bool, str]:
    """Bonifica i task LHM duplicati o con trigger ONLOGON (silenziosa se Admin, o con 1 click UAC se consenti_uac=True)."""
    is_admin = _e_amministratore()
    if not is_admin and not consenti_uac:
        return False, ""

    tasks = ha_task_lhm_da_bonificare()
    if not tasks:
        return True, ""

    exe_target = exe_path if (exe_path and isinstance(exe_path, str) and os.path.isfile(exe_path)) else None
    if not exe_target:
        exe_target = trova_libre_hardware_monitor(base_dir=base_dir)
    if not exe_target or not os.path.isfile(exe_target):
        for t in tasks:
            exe_target = _estrai_exe_da_task_xml(t)
            if exe_target:
                break

    if not is_admin:
        script = _crea_script_bonifica_lhm_ps(tasks, exe_target, avvia_dopo=True)
        encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
        try:
            ret = ctypes.windll.shell32.ShellExecuteW(
                None,
                "runas",
                "powershell.exe",
                f"-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -EncodedCommand {encoded}",
                None,
                0,
            )
            if ret > 32:
                return True, (
                    f"Bonifica LHM avviata con UAC: rimozione task ({', '.join(tasks)}) "
                    f"e configurazione '{LHM_AUTOSTART_TASK_NAME}' solo on-demand (nessun avvio con Windows)."
                )
            return False, "Bonifica task LHM annullata nella finestra UAC di Windows."
        except Exception as exc:
            return False, f"Errore durante la bonifica UAC dei task LHM: {exc}"

    for t in tasks:
        for action in ("/End", "/Delete"):
            cmd = ["schtasks", action, "/TN", t]
            if action == "/Delete":
                cmd.append("/F")
            try:
                subprocess.run(
                    cmd,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=10,
                    creationflags=NO_WINDOW,
                )
            except Exception:
                pass

    if _conta_processi_lhm() > 1:
        try:
            subprocess.run(
                ["taskkill", "/IM", "LibreHardwareMonitor.exe", "/T", "/F"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=10,
                creationflags=NO_WINDOW,
            )
        except Exception:
            pass

    if exe_target and os.path.isfile(exe_target):
        ok_reg, _ = registra_avvio_automatico_lhm(exe_target, avvia_subito=False)
        if not ok_reg:
            script_fb = _crea_script_bonifica_lhm_ps([], exe_target, avvia_dopo=False)
            encoded_fb = base64.b64encode(script_fb.encode("utf-16-le")).decode("ascii")
            try:
                subprocess.run(
                    ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-EncodedCommand", encoded_fb],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=15,
                    creationflags=NO_WINDOW,
                )
            except Exception:
                pass

    return True, (
        f"Bonifica LHM completata: rimossi task duplicati/ONLOGON ({', '.join(tasks)}) "
        f"e configurato '{LHM_AUTOSTART_TASK_NAME}' solo on-demand (nessun avvio con Windows)."
    )


def _trova_task_avvio_lhm_esistente() -> str | None:
    """Restituisce il nome dell'attività pianificata LHM già presente (nostra o preesistente es. LibreHardwareMonitor_Auto)."""
    if _task_avvio_lhm_esiste():
        return LHM_AUTOSTART_TASK_NAME
    # Rispetta eventuali mock di _task_avvio_lhm_esiste nei test unitari
    if getattr(_task_avvio_lhm_esiste, "__module__", "") != __name__:
        return None
    try:
        res = subprocess.run(
            ["schtasks", "/Query", "/FO", "CSV", "/V"],
            capture_output=True,
            text=True,
            encoding="cp850",
            errors="ignore",
            timeout=10,
            creationflags=NO_WINDOW,
        )
        if res.returncode != 0 or not res.stdout:
            return None
        for row in csv.reader(io.StringIO(res.stdout)):
            if len(row) < 2:
                continue
            if any("librehardwaremonitor.exe" in col.lower() for col in row[1:]):
                nome_task = row[1].strip().lstrip("\\")
                if nome_task:
                    return nome_task
    except Exception:
        pass
    return None


def _genera_xml_task_lhm_ondemand(exe_abs: str) -> str:
    """Genera l'XML Task Scheduler 1.2 per avviare LHM on-demand (senza trigger ONLOGON) con privilegi elevati."""
    exe_xml = html.escape(exe_abs, quote=False)
    user_dom = os.environ.get("USERDOMAIN", "").strip()
    user_name = os.environ.get("USERNAME", "").strip()
    if user_name:
        user_id = f"{user_dom}\\{user_name}" if user_dom else user_name
        user_line = f"      <UserId>{html.escape(user_id, quote=False)}</UserId>\n"
    else:
        user_line = ""
    return (
        '<?xml version="1.0" encoding="UTF-16"?>\n'
        '<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">\n'
        "  <Triggers />\n"
        "  <Principals>\n"
        '    <Principal id="Author">\n'
        f"{user_line}"
        "      <LogonType>InteractiveToken</LogonType>\n"
        "      <RunLevel>HighestAvailable</RunLevel>\n"
        "    </Principal>\n"
        "  </Principals>\n"
        "  <Settings>\n"
        "    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>\n"
        "    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>\n"
        "    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>\n"
        "    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>\n"
        "    <Enabled>true</Enabled>\n"
        "  </Settings>\n"
        '  <Actions Context="Author">\n'
        "    <Exec>\n"
        f"      <Command>{exe_xml}</Command>\n"
        "    </Exec>\n"
        "  </Actions>\n"
        "</Task>\n"
    )


def registra_avvio_automatico_lhm(exe_path: str, avvia_subito: bool = False) -> tuple[bool, str]:
    """Registra un'attività pianificata Windows on-demand (privilegi elevati, nessun trigger ONLOGON).

    LHM non si avvia all'apertura di Windows, ma viene lanciato senza UAC solo quando si apre PC Agent AI.
    Se esiste già un'attività pianificata LHM (nostra o preesistente), la riusa evitando duplicati.
    Se avvia_subito=True, esegue anche immediatamente l'attività nella stessa elevazione UAC (1 solo click).
    """
    if not exe_path or not isinstance(exe_path, str) or not os.path.isfile(exe_path):
        return False, "Eseguibile LibreHardwareMonitor.exe non valido per l'avvio automatico."

    exe_abs = os.path.abspath(exe_path)
    if any(ch in exe_abs for ch in ('"', "&", "|", ";", "^", "%", "<", ">", "\n", "\r")):
        return False, "Percorso eseguibile LibreHardwareMonitor non valido."

    task_esistente = _trova_task_avvio_lhm_esistente()
    if task_esistente:
        if avvia_subito:
            avvia_libre_hardware_monitor(silenzioso=True)
        return True, f"Task LHM ('{task_esistente}') già registrato (riuso senza duplicati)."

    try:
        is_admin = bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        is_admin = False

    xml_content = _genera_xml_task_lhm_ondemand(exe_abs)
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-16",
            prefix="pc_agent_ai_lhm_",
            suffix=".xml",
            delete=False,
        ) as tmp_xml:
            tmp_xml.write(xml_content)
            xml_path = tmp_xml.name
    except Exception as exc:
        return False, f"Impossibile preparare la definizione del task LHM: {exc}"

    if is_admin:
        try:
            res = subprocess.run(
                [
                    "schtasks", "/Create",
                    "/TN", LHM_AUTOSTART_TASK_NAME,
                    "/XML", xml_path,
                    "/F",
                ],
                capture_output=True,
                text=True,
                encoding="cp850",
                errors="ignore",
                timeout=15,
                creationflags=NO_WINDOW,
            )
            if res.returncode == 0:
                if avvia_subito:
                    subprocess.run(
                        ["schtasks", "/Run", "/TN", LHM_AUTOSTART_TASK_NAME],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=5,
                        creationflags=NO_WINDOW,
                    )
                return True, f"Task LHM on-demand registrato ('{LHM_AUTOSTART_TASK_NAME}'): partirà minimizzato senza UAC solo con PC Agent AI."
            err = (res.stderr or res.stdout or f"codice {res.returncode}").strip()
            return False, f"Impossibile registrare il task LHM: {err}"
        except Exception as exc:
            return False, f"Errore registrazione task LHM: {exc}"
        finally:
            try:
                os.remove(xml_path)
            except OSError:
                pass

    create_args = f'/Create /TN "{LHM_AUTOSTART_TASK_NAME}" /XML "{xml_path}" /F'
    try:
        if avvia_subito:
            cmd_args = f'/c schtasks.exe {create_args} && schtasks.exe /Run /TN "{LHM_AUTOSTART_TASK_NAME}"'
            ret = ctypes.windll.shell32.ShellExecuteW(None, "runas", "cmd.exe", cmd_args, None, 0)
        else:
            ret = ctypes.windll.shell32.ShellExecuteW(None, "runas", "schtasks.exe", create_args, None, 0)
        if ret > 32:
            return True, (
                f"Task LHM on-demand registrato ('{LHM_AUTOSTART_TASK_NAME}'): "
                "partirà minimizzato senza UAC solo all'apertura di PC Agent AI."
            )
        return False, "Registrazione task LHM annullata nella finestra UAC di Windows."
    except Exception as exc:
        return False, f"Errore durante la registrazione UAC del task LHM: {exc}"


def _percorso_lhm_configurabile(exe_path: str, base_dir: str = BASE_DIR) -> bool:
    """True se LibreHardwareMonitor.exe è nella cartella locale o in una cartella utente scrivibile (es. WinGet)."""
    if not exe_path or not isinstance(exe_path, str):
        return False
    exe_real = os.path.realpath(exe_path)
    radici = [os.path.realpath(os.path.join(base_dir, LHM_LOCAL_REL_DIR))]
    local_app = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app:
        radici.append(os.path.realpath(local_app))
    return any(exe_real.startswith(r + os.sep) for r in radici if r)


def avvia_libre_hardware_monitor(base_dir: str = BASE_DIR, silenzioso: bool = False) -> tuple[bool, str]:
    """Avvia LibreHardwareMonitor.exe minimizzato in background (prima via task senza UAC, poi via UAC se consentito)."""
    if _lhm_web_server_attivo():
        return True, "LibreHardwareMonitor è già attivo su http://localhost:8085."
    if _lhm_processo_attivo():
        return True, "LibreHardwareMonitor è già in esecuzione."

    exe_path = trova_libre_hardware_monitor(base_dir=base_dir)
    if not exe_path or not os.path.isfile(exe_path):
        return False, "LibreHardwareMonitor.exe non trovato. Esegui l'installer per scaricarlo automaticamente."

    if _percorso_lhm_configurabile(exe_path, base_dir):
        configura_lhm_config(exe_path)

    # Avvio zero-click senza UAC tramite attività pianificata (nostra o preesistente)
    task_nome = _trova_task_avvio_lhm_esistente()
    if task_nome:
        try:
            res = subprocess.run(
                ["schtasks", "/Run", "/TN", task_nome],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
                creationflags=NO_WINDOW,
            )
            if res.returncode == 0:
                return True, f"LibreHardwareMonitor avviato automaticamente in background (senza UAC): {exe_path}"
        except Exception:
            pass

    if silenzioso:
        return False, "Avvio automatico silenzioso LHM non ancora configurato (esegui install.bat per registrarlo)."

    if _e_amministratore():
        try:
            si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            si.wShowWindow = 7
            subprocess.Popen(
                [exe_path],
                cwd=os.path.dirname(exe_path),
                startupinfo=si,
            )
            return True, f"LibreHardwareMonitor avviato in background (Admin, minimizzato): {exe_path}"
        except Exception as exc:
            return False, f"Errore durante l'avvio di LibreHardwareMonitor: {exc}"

    try:
        # SW_SHOWMINNOACTIVE = 7: avvia minimizzato senza rubare il focus
        ret = ctypes.windll.shell32.ShellExecuteW(
            None, "runas", exe_path, None, os.path.dirname(exe_path), 7
        )
        if ret > 32:
            return True, f"LibreHardwareMonitor avviato in background (minimizzato): {exe_path}"
        return False, "Avvio di LibreHardwareMonitor annullato nella finestra UAC di Windows."
    except Exception as exc:
        return False, f"Errore durante l'avvio di LibreHardwareMonitor: {exc}"


def chiudi_libre_hardware_monitor(silenzioso: bool = False) -> tuple[bool, str]:
    """Chiude LibreHardwareMonitor.exe insieme a PC Agent AI (task pianificato, taskkill diretto o fallback UAC)."""
    if not _lhm_processo_attivo():
        return True, "LibreHardwareMonitor non è in esecuzione."

    # 1. Prova prima a fermare il processo via attività pianificata Windows (senza UAC)
    task_nome = _trova_task_avvio_lhm_esistente()
    if task_nome:
        try:
            subprocess.run(
                ["schtasks", "/End", "/TN", task_nome],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
                creationflags=NO_WINDOW,
            )
            if not _lhm_processo_attivo():
                return True, "LibreHardwareMonitor chiuso tramite attività pianificata."
        except Exception:
            pass

    # 2. Prova chiusura diretta con taskkill /F (necessario perché minCloseMenuItem=true minimizza su WM_CLOSE)
    try:
        res = subprocess.run(
            ["taskkill", "/IM", "LibreHardwareMonitor.exe", "/T", "/F"],
            capture_output=True,
            text=True,
            encoding="cp850",
            errors="ignore",
            timeout=5,
            creationflags=NO_WINDOW,
        )
        if res.returncode == 0 or not _lhm_processo_attivo():
            return True, "LibreHardwareMonitor chiuso correttamente."
    except Exception:
        pass

    if silenzioso:
        return False, "Impossibile chiudere LibreHardwareMonitor senza privilegi elevati."

    # 3. Fallback elevato UAC se LHM gira come Amministratore e l'app come utente standard
    try:
        ret = ctypes.windll.shell32.ShellExecuteW(
            None, "runas", "taskkill.exe", "/IM LibreHardwareMonitor.exe /T /F", None, 0
        )
        if ret > 32:
            return True, "LibreHardwareMonitor chiuso con privilegi elevati."
        return False, "Chiusura di LibreHardwareMonitor annullata nella finestra UAC di Windows."
    except Exception as exc:
        return False, f"Errore durante la chiusura di LibreHardwareMonitor: {exc}"


def _rileva_dotnet_major_da_lhm(exe_path: str, default_major: int = 10) -> int:
    """Legge la versione major .NET richiesta da LibreHardwareMonitor.runtimeconfig.json, se presente."""
    if not exe_path:
        return default_major
    cfg_path = os.path.join(os.path.dirname(exe_path), "LibreHardwareMonitor.runtimeconfig.json")
    if not os.path.isfile(cfg_path):
        return default_major
    try:
        with open(cfg_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        ro = data.get("runtimeOptions", {}) if isinstance(data, dict) else {}
        tfm = str(ro.get("tfm") or "")
        m = re.search(r"net(\d+)\.", tfm)
        if m:
            return int(m.group(1))
        for fw in ro.get("frameworks", []) or ([ro.get("framework")] if ro.get("framework") else []):
            if isinstance(fw, dict) and "WindowsDesktop" in str(fw.get("name") or ""):
                ver = str(fw.get("version") or "")
                m_ver = re.match(r"^(\d+)\.", ver)
                if m_ver:
                    return int(m_ver.group(1))
    except Exception:
        pass
    return default_major


def _dotnet_desktop_runtime_installato(major: int = 10) -> bool:
    """Verifica se .NET Desktop Runtime (es. 10.x) è già installato sul sistema."""
    prog_files = os.environ.get("ProgramFiles", r"C:\Program Files")
    for base_pf in dict.fromkeys((prog_files, r"C:\Program Files")):
        shared_dir = os.path.join(base_pf, "dotnet", "shared", "Microsoft.WindowsDesktop.App")
        if os.path.isdir(shared_dir):
            try:
                for entry in os.scandir(shared_dir):
                    if entry.is_dir() and entry.name.startswith(f"{major}."):
                        return True
            except OSError:
                pass
    try:
        res = subprocess.run(
            ["dotnet", "--list-runtimes"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=6,
            creationflags=NO_WINDOW,
        )
        if res.returncode == 0:
            pattern = re.compile(rf"Microsoft\.WindowsDesktop\.App\s+{major}\.\d+\.\d+", re.IGNORECASE)
            if pattern.search(res.stdout or ""):
                return True
    except (OSError, subprocess.SubprocessError):
        pass
    return False


def _is_trusted_dotnet_url(url: str) -> bool:
    """Verifica che l'URL di download .NET usi HTTPS e punti a host ufficiali Microsoft."""
    if not isinstance(url, str) or not url.strip():
        return False
    try:
        parsed = urllib.parse.urlparse(url.strip())
    except ValueError:
        return False
    return parsed.scheme == "https" and (parsed.hostname or "").lower() in DOTNET_TRUSTED_HOSTS


def _scarica_e_installa_dotnet_da_microsoft(major: int = 10, log_cb=None) -> tuple[bool, str]:
    """Scarica e installa silenziosamente .NET Desktop Runtime dal feed ufficiale Microsoft."""
    meta_url = f"https://builds.dotnet.microsoft.com/dotnet/release-metadata/{major}.0/releases.json"
    if not _is_trusted_dotnet_url(meta_url):
        return False, "URL metadata .NET non valido."
    try:
        req = urllib.request.Request(meta_url, headers={"User-Agent": f"PC_Agent_AI/{APP_VERSION}"})
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_SEC) as resp:  # nosec B310
            meta = json.loads(resp.read(4 * 1024 * 1024).decode("utf-8", errors="ignore"))
    except Exception as exc:
        return False, f"Impossibile interrogare il feed Microsoft .NET {major}.0: {exc}"

    arch = "arm64" if os.environ.get("PROCESSOR_ARCHITECTURE", "").strip().upper() == "ARM64" else "x64"
    dl_url = ""
    for rel in meta.get("releases", []) if isinstance(meta, dict) else []:
        if not isinstance(rel, dict):
            continue
        wd = rel.get("windowsdesktop") or {}
        for fitem in wd.get("files", []) if isinstance(wd, dict) else []:
            if not isinstance(fitem, dict):
                continue
            if fitem.get("rid") == f"win-{arch}" and str(fitem.get("name", "")).endswith(".exe"):
                dl_url = str(fitem.get("url") or "").strip()
                break
        if dl_url:
            break

    if not dl_url or not _is_trusted_dotnet_url(dl_url):
        return False, f"Installer .NET Desktop Runtime {major}.0 ({arch}) non trovato."

    if log_cb:
        log_cb(f"Download .NET Desktop Runtime {major}.0 ({arch}) da Microsoft...")
    tmp_exe = os.path.join(tempfile.gettempdir(), f"windowsdesktop-runtime-{major}-{arch}.exe")
    try:
        req_dl = urllib.request.Request(dl_url, headers={"User-Agent": f"PC_Agent_AI/{APP_VERSION}"})
        with urllib.request.urlopen(req_dl, timeout=LHM_DOWNLOAD_TIMEOUT_SEC) as resp:  # nosec B310
            with open(tmp_exe, "wb") as out_f:
                shutil.copyfileobj(resp, out_f)
        if log_cb:
            log_cb(f"Installazione silenziosa .NET Desktop Runtime {major}.0 in corso...")
        proc = subprocess.run(
            [tmp_exe, "/install", "/quiet", "/norestart"],
            capture_output=True,
            text=True,
            timeout=180,
            creationflags=NO_WINDOW,
        )
        if proc.returncode in (0, 3010):
            return True, f".NET Desktop Runtime {major}.0 installato correttamente."
        return False, f"Installer .NET terminato con codice {proc.returncode}."
    except Exception as exc:
        return False, f"Errore installazione .NET Desktop Runtime {major}.0: {exc}"
    finally:
        try:
            if os.path.isfile(tmp_exe):
                os.remove(tmp_exe)
        except OSError:
            pass


def assicura_dotnet_desktop_runtime(major: int = 10, log_cb=None) -> tuple[bool, str]:
    """Verifica e installa automaticamente .NET Desktop Runtime se mancante (winget + fallback Microsoft)."""
    if _dotnet_desktop_runtime_installato(major):
        return True, f".NET Desktop Runtime {major}.x già installato."

    if log_cb:
        log_cb(f".NET Desktop Runtime {major}.x non rilevato: avvio installazione automatica...")

    if shutil.which("winget"):
        try:
            res = subprocess.run(
                [
                    "winget",
                    "install",
                    "-e",
                    "--id",
                    f"Microsoft.DotNet.DesktopRuntime.{major}",
                    "--accept-package-agreements",
                    "--accept-source-agreements",
                    "--silent",
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=180,
                creationflags=NO_WINDOW,
            )
            if res.returncode == 0 or _dotnet_desktop_runtime_installato(major):
                msg = f".NET Desktop Runtime {major}.x installato tramite winget."
                if log_cb:
                    log_cb(msg)
                return True, msg
        except (OSError, subprocess.SubprocessError):
            pass

    return _scarica_e_installa_dotnet_da_microsoft(major=major, log_cb=log_cb)


def step_verifica_lhm(base_dir: str = BASE_DIR, log_cb=None, progress_cb=None) -> tuple[str, str]:
    """Verifica se LibreHardwareMonitor è installato, altrimenti lo scarica, configura 127.0.0.1:8085 e registra l'avvio automatico.

    Restituisce (stato, messaggio) dove stato è 'ok' oppure 'warn' (LHM è opzionale).
    """
    if log_cb:
        log_cb("Ricerca di LibreHardwareMonitor sul sistema...")
    trovato = trova_libre_hardware_monitor(base_dir=base_dir)
    if trovato:
        if os.path.isfile(trovato):
            dotnet_major = _rileva_dotnet_major_da_lhm(trovato)
            ok_dn, msg_dn = assicura_dotnet_desktop_runtime(major=dotnet_major, log_cb=log_cb)
            if log_cb and not ok_dn:
                log_cb(f"Avviso .NET Desktop Runtime: {msg_dn}")
            if _percorso_lhm_configurabile(trovato, base_dir) and not _lhm_processo_attivo():
                ok_cfg, cfg_msg = configura_lhm_config(trovato)
                if ok_cfg and log_cb:
                    log_cb(cfg_msg)
            ok_auto, auto_msg = registra_avvio_automatico_lhm(trovato)
            if log_cb:
                log_cb(auto_msg if ok_auto else f"Avviso avvio automatico LHM: {auto_msg}")
            avvia_libre_hardware_monitor(base_dir=base_dir, silenzioso=True)
        msg = f"LibreHardwareMonitor già presente: {trovato}"
        if log_cb:
            log_cb(msg)
        if progress_cb:
            progress_cb(100)
        return "ok", msg

    if log_cb:
        log_cb("LibreHardwareMonitor non trovato. Avvio download dell'ultima release ufficiale...")
    dest_dir = os.path.join(base_dir, LHM_LOCAL_REL_DIR)
    res = scarica_libre_hardware_monitor(dest_dir=dest_dir, on_progress=progress_cb)
    if res["ok"]:
        msg = res["messaggio"]
        if log_cb:
            log_cb(msg)
        if res.get("path"):
            if os.path.isfile(res["path"]):
                dotnet_major = _rileva_dotnet_major_da_lhm(res["path"])
                ok_dn, msg_dn = assicura_dotnet_desktop_runtime(major=dotnet_major, log_cb=log_cb)
                if log_cb and not ok_dn:
                    log_cb(f"Avviso .NET Desktop Runtime: {msg_dn}")
            ok_cfg, cfg_msg = configura_lhm_config(res["path"])
            if log_cb:
                log_cb(cfg_msg if ok_cfg else f"Avviso configurazione LHM: {cfg_msg}")
            ok_auto, auto_msg = registra_avvio_automatico_lhm(res["path"])
            if log_cb:
                log_cb(auto_msg if ok_auto else f"Avviso avvio automatico LHM: {auto_msg}")
            avvia_libre_hardware_monitor(base_dir=base_dir, silenzioso=True)
        if log_cb:
            log_cb("Web Server LHM preconfigurato su 127.0.0.1:8085 (solo localhost) con avvio automatico minimizzato.")
        return "ok", msg

    warn_msg = (
        f"Avviso (opzionale): {res['messaggio']} "
        "L'app funzionerà comunque senza sensori CPU/ventole LHM."
    )
    if log_cb:
        log_cb(warn_msg)
    return "warn", warn_msg


def step_configura_env(base_dir: str = BASE_DIR, log_cb=None) -> tuple[bool, str]:
    """Crea config/.env da config/.env.example se non già presente."""
    env_config = os.path.join(base_dir, "config", ".env")
    env_root = os.path.join(base_dir, ".env")
    env_example = os.path.join(base_dir, "config", ".env.example")

    if os.path.isfile(env_config) or os.path.isfile(env_root):
        msg = "File .env già configurato."
        if log_cb:
            log_cb(msg)
        return True, msg

    if not os.path.isfile(env_example):
        msg = "Template config\\.env.example non trovato (passaggio saltato)."
        if log_cb:
            log_cb(msg)
        return True, msg

    try:
        shutil.copyfile(env_example, env_config)
        msg = "File config\\.env creato da config\\.env.example. Inserisci la tua GEMINI_API_KEY."
        if log_cb:
            log_cb(msg)
        return True, msg
    except Exception as exc:
        return False, f"Errore creazione config\\.env: {exc}"


def step_crea_collegamento_desktop(base_dir: str = BASE_DIR, log_cb=None) -> tuple[str, str]:
    """Crea il collegamento 'PC Agent AI.lnk' sul Desktop Windows."""
    target_bat = os.path.join(base_dir, "avvia_agent.bat")
    icon_assets = os.path.join(base_dir, "doc", "assets", "icon.ico")
    icon_root = os.path.join(base_dir, "icon.ico")
    icon_path = icon_assets if os.path.isfile(icon_assets) else (icon_root if os.path.isfile(icon_root) else "")

    ps_script = (
        "$s = New-Object -ComObject WScript.Shell; "
        "$lnk = $s.CreateShortcut([Environment]::GetFolderPath('Desktop') + '\\PC Agent AI.lnk'); "
        f"$lnk.TargetPath = '{target_bat.replace(chr(39), chr(39)*2)}'; "
        f"$lnk.WorkingDirectory = '{base_dir.replace(chr(39), chr(39)*2)}'; "
        "$lnk.WindowStyle = 7; "
        "$lnk.Description = 'PC Agent AI - Monitor & Optimizer'; "
        + (
            f"$lnk.IconLocation = '{icon_path.replace(chr(39), chr(39)*2)}'; "
            if icon_path
            else "$lnk.IconLocation = $env:SystemRoot + '\\System32\\imageres.dll,109'; "
        )
        + "$lnk.Save()"
    )
    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_script],
            capture_output=True,
            text=True,
            timeout=20,
            creationflags=NO_WINDOW,
        )
        if res.returncode == 0:
            msg = "Collegamento 'PC Agent AI' creato sul Desktop."
            if log_cb:
                log_cb(msg)
            return "ok", msg
        msg = "Avviso: impossibile creare automaticamente il collegamento sul Desktop."
        if log_cb:
            log_cb(msg)
        return "warn", msg
    except Exception as exc:
        msg = f"Avviso: collegamento Desktop non creato ({exc})."
        if log_cb:
            log_cb(msg)
        return "warn", msg


class InstallerGUI:
    """Piccola interfaccia grafica Tkinter che mostra lo stato di avanzamento dell'installazione."""

    BG_DARK = "#1e1e1e"
    BG_PANEL = "#252526"
    BG_LOG = "#141414"
    FG_TEXT = "#f0f0f0"
    FG_MUTED = "#9e9e9e"
    ACCENT = "#007acc"
    COLOR_OK = "#4ec9b0"
    COLOR_WARN = "#ffb74d"
    COLOR_ERR = "#ff5252"

    def __init__(self, root: tk.Tk | tk.Toplevel, base_dir: str = BASE_DIR, auto_start: bool = True):
        self.root = root
        self.base_dir = base_dir
        self._in_corso = False
        self._install_ok = False
        self.step_labels: dict[str, tuple[tk.Label, tk.Label]] = {}

        self.root.title(f"PC Agent AI v{APP_VERSION} — Installazione")
        self.root.geometry("580x460")
        self.root.minsize(520, 420)
        self.root.configure(bg=self.BG_DARK)

        icon_path = os.path.join(self.base_dir, "doc", "assets", "icon.ico")
        if os.path.isfile(icon_path):
            try:
                self.root.iconbitmap(icon_path)
            except Exception:
                pass

        self._costruisci_ui()

        if auto_start:
            self.root.after(150, self.avvia_installazione)

    def _costruisci_ui(self) -> None:
        # Intestazione
        header = tk.Frame(self.root, bg=self.BG_PANEL, padx=16, pady=12)
        header.pack(fill=tk.X)
        tk.Label(
            header,
            text="Elpool Agent PC — Installazione Automatica",
            font=("Segoe UI", 12, "bold"),
            bg=self.BG_PANEL,
            fg=self.FG_TEXT,
        ).pack(anchor="w")
        tk.Label(
            header,
            text=f"Versione {APP_VERSION} • Configurazione ambiente e LibreHardwareMonitor",
            font=("Segoe UI", 9),
            bg=self.BG_PANEL,
            fg=self.FG_MUTED,
        ).pack(anchor="w", pady=(2, 0))

        # Barra bottoni inferiore (ancorata in basso prima dell'area log)
        footer = tk.Frame(self.root, bg=self.BG_PANEL, padx=14, pady=10)
        footer.pack(side=tk.BOTTOM, fill=tk.X)

        self.btn_chiudi = tk.Button(
            footer,
            text="Close",
            width=12,
            bg="#3a3a3d",
            fg=self.FG_TEXT,
            activebackground="#4c4c50",
            activeforeground="#ffffff",
            relief=tk.FLAT,
            state=tk.DISABLED,
            command=self.root.destroy,
        )
        self.btn_chiudi.pack(side=tk.RIGHT, padx=(8, 0))

        self.btn_avvia = tk.Button(
            footer,
            text="Launch App",
            width=14,
            bg=self.ACCENT,
            fg="#ffffff",
            activebackground="#1a8cd8",
            activeforeground="#ffffff",
            relief=tk.FLAT,
            state=tk.DISABLED,
            command=self._avvia_applicazione,
        )
        self.btn_avvia.pack(side=tk.RIGHT)

        # Stato corrente + progress bar
        prog_frame = tk.Frame(self.root, bg=self.BG_DARK, padx=16, pady=10)
        prog_frame.pack(fill=tk.X)

        top_prog = tk.Frame(prog_frame, bg=self.BG_DARK)
        top_prog.pack(fill=tk.X)

        self.lbl_stato = tk.Label(
            top_prog,
            text="Preparazione installazione...",
            font=("Segoe UI", 9, "bold"),
            bg=self.BG_DARK,
            fg=self.FG_TEXT,
            anchor="w",
        )
        self.lbl_stato.pack(side=tk.LEFT, fill=tk.X, expand=True)

        self.lbl_percentuale = tk.Label(
            top_prog,
            text="0%",
            font=("Segoe UI", 9, "bold"),
            bg=self.BG_DARK,
            fg=self.COLOR_OK,
            anchor="e",
        )
        self.lbl_percentuale.pack(side=tk.RIGHT)

        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure(
            "Install.Horizontal.TProgressbar",
            troughcolor=self.BG_PANEL,
            background=self.ACCENT,
            bordercolor=self.BG_PANEL,
            lightcolor=self.ACCENT,
            darkcolor=self.ACCENT,
        )
        self.progress = ttk.Progressbar(
            prog_frame,
            style="Install.Horizontal.TProgressbar",
            orient=tk.HORIZONTAL,
            mode="determinate",
            maximum=100,
            value=0,
        )
        self.progress.pack(fill=tk.X, pady=(6, 0))

        # Lista step con icone stato
        steps_frame = tk.Frame(self.root, bg=self.BG_PANEL, padx=14, pady=8)
        steps_frame.pack(fill=tk.X, padx=16, pady=(2, 8))

        for step_id, titolo in INSTALL_STEPS:
            row = tk.Frame(steps_frame, bg=self.BG_PANEL)
            row.pack(fill=tk.X, pady=2)
            lbl_icon = tk.Label(
                row,
                text="○",
                width=3,
                font=("Segoe UI", 9, "bold"),
                bg=self.BG_PANEL,
                fg=self.FG_MUTED,
            )
            lbl_icon.pack(side=tk.LEFT)
            lbl_txt = tk.Label(
                row,
                text=titolo,
                font=("Segoe UI", 9),
                bg=self.BG_PANEL,
                fg=self.FG_MUTED,
                anchor="w",
            )
            lbl_txt.pack(side=tk.LEFT, fill=tk.X, expand=True)
            self.step_labels[step_id] = (lbl_icon, lbl_txt)

        # Log dettagliato
        log_frame = tk.Frame(self.root, bg=self.BG_DARK, padx=16)
        log_frame.pack(fill=tk.BOTH, expand=True, pady=(0, 10))

        self.txt_log = scrolledtext.ScrolledText(
            log_frame,
            height=8,
            bg=self.BG_LOG,
            fg="#dcdcdc",
            font=("Consolas", 9),
            relief=tk.FLAT,
            state=tk.DISABLED,
            wrap=tk.WORD,
        )
        self.txt_log.pack(fill=tk.BOTH, expand=True)

    def _aggiorna_progresso_ui(self, valore: float, stato_testo: str | None = None) -> None:
        pct = max(0, min(100, int(round(valore))))
        self.progress["value"] = pct
        self.lbl_percentuale.config(text=f"{pct}%")
        if stato_testo is not None:
            self.lbl_stato.config(text=stato_testo)

    def _aggiorna_step_ui(self, step_id: str, stato: str) -> None:
        if step_id not in self.step_labels:
            return
        lbl_icon, lbl_txt = self.step_labels[step_id]
        mappa = {
            "pending": ("○", self.FG_MUTED),
            "running": ("⏳", "#4fc1ff"),
            "ok": ("✓", self.COLOR_OK),
            "warn": ("⚠", self.COLOR_WARN),
            "error": ("✗", self.COLOR_ERR),
        }
        icona, colore = mappa.get(stato, ("○", self.FG_MUTED))
        lbl_icon.config(text=icona, fg=colore)
        lbl_txt.config(fg=self.FG_TEXT if stato in ("running", "ok", "warn", "error") else self.FG_MUTED)

    def _scrivi_log_ui(self, messaggio: str) -> None:
        self.txt_log.config(state=tk.NORMAL)
        self.txt_log.insert(tk.END, messaggio + "\n")
        self.txt_log.see(tk.END)
        self.txt_log.config(state=tk.DISABLED)

    def _log(self, messaggio: str) -> None:
        self.root.after(0, self._scrivi_log_ui, messaggio)

    def _set_step(self, step_id: str, stato: str) -> None:
        self.root.after(0, self._aggiorna_step_ui, step_id, stato)

    def _set_progress(self, valore: float, stato_testo: str | None = None) -> None:
        self.root.after(0, self._aggiorna_progresso_ui, valore, stato_testo)

    def avvia_installazione(self) -> None:
        """Avvia la pipeline di installazione su thread daemon."""
        if self._in_corso:
            return
        self._in_corso = True
        threading.Thread(target=self._esegui_pipeline, daemon=True).start()

    def _esegui_pipeline(self) -> None:
        try:
            # Step 1: .venv (0% -> 20%)
            self._set_step("venv", "running")
            self._set_progress(5, "[1/5] Creazione ambiente virtuale (.venv)...")
            ok, msg = step_crea_venv(self.base_dir, log_cb=self._log)
            self._set_step("venv", "ok" if ok else "error")
            if not ok:
                self._termina(False, msg)
                return
            self._set_progress(20)

            # Step 2: dipendenze (20% -> 55%)
            self._set_step("deps", "running")
            self._set_progress(25, "[2/5] Installazione dipendenze Python...")
            ok, msg = step_installa_dipendenze(self.base_dir, log_cb=self._log)
            self._set_step("deps", "ok" if ok else "error")
            if not ok:
                self._termina(False, msg)
                return
            self._set_progress(55)

            # Step 3: LibreHardwareMonitor (55% -> 80%)
            self._set_step("lhm", "running")
            self._set_progress(58, "[3/5] Verifica / download LibreHardwareMonitor...")

            def _on_lhm_progress(sub_pct: int) -> None:
                tot = 58 + (sub_pct * 22 / 100.0)
                self._set_progress(tot, f"[3/5] Download LibreHardwareMonitor ({sub_pct}%)...")

            stato_lhm, _ = step_verifica_lhm(
                self.base_dir,
                log_cb=self._log,
                progress_cb=_on_lhm_progress,
            )
            self._set_step("lhm", stato_lhm)
            self._set_progress(80)

            # Step 4: config/.env (80% -> 90%)
            self._set_step("env", "running")
            self._set_progress(82, "[4/5] Configurazione file config\\.env...")
            ok, msg = step_configura_env(self.base_dir, log_cb=self._log)
            self._set_step("env", "ok" if ok else "error")
            if not ok:
                self._termina(False, msg)
                return
            self._set_progress(90)

            # Step 5: Collegamento Desktop (90% -> 100%)
            self._set_step("shortcut", "running")
            self._set_progress(92, "[5/5] Creazione collegamento sul Desktop...")
            stato_lnk, _ = step_crea_collegamento_desktop(self.base_dir, log_cb=self._log)
            self._set_step("shortcut", stato_lnk)

            self._termina(True, "Installazione completata con successo!")
        except Exception as exc:
            self._termina(False, f"Errore imprevisto durante l'installazione: {exc}")

    def _termina(self, successo: bool, messaggio: str) -> None:
        self._in_corso = False
        self._install_ok = successo

        def _fine_ui() -> None:
            if successo:
                self._aggiorna_progresso_ui(100, messaggio)
                self.lbl_stato.config(fg=self.COLOR_OK)
                self._scrivi_log_ui("\n=== Installazione completata! ===")
                self._scrivi_log_ui("Ricorda di inserire GEMINI_API_KEY in config\\.env per il chatbot AI.")
                self.btn_avvia.config(state=tk.NORMAL)
            else:
                self.lbl_stato.config(text=f"Errore: {messaggio}", fg=self.COLOR_ERR)
                self._scrivi_log_ui(f"\n[ERRORE] {messaggio}")
            self.btn_chiudi.config(state=tk.NORMAL)

        self.root.after(0, _fine_ui)

    def _avvia_applicazione(self) -> None:
        venv_pythonw = os.path.join(self.base_dir, ".venv", "Scripts", "pythonw.exe")
        try:
            if os.path.isfile(venv_pythonw):
                subprocess.Popen(
                    [venv_pythonw, "-m", "modules.agent_win11"],
                    cwd=self.base_dir,
                    creationflags=NO_WINDOW,
                )
            else:
                subprocess.Popen(
                    [sys.executable, "-m", "modules.agent_win11"],
                    cwd=self.base_dir,
                    creationflags=NO_WINDOW,
                )
        except Exception as exc:
            self._scrivi_log_ui(f"[AVVISO] Impossibile avviare l'app automaticamente: {exc}")
            return
        self.root.destroy()


def _pid_ancora_attivo(pid: int) -> bool:
    """Verifica senza eccezioni se un PID è ancora vivo su Windows."""
    if psutil is not None:
        try:
            return bool(psutil.pid_exists(pid))
        except Exception:
            pass
    try:
        kernel32 = ctypes.windll.kernel32
        SYNCHRONIZE = 0x00100000
        handle = kernel32.OpenProcess(SYNCHRONIZE, False, int(pid))
        if not handle:
            return False
        try:
            WAIT_TIMEOUT = 0x00000102
            return kernel32.WaitForSingleObject(handle, 0) == WAIT_TIMEOUT
        finally:
            kernel32.CloseHandle(handle)
    except Exception:
        return False


def _attendi_chiusura_pid(pid: int | None, timeout_sec: float = 15.0) -> None:
    """Attende fino a timeout_sec che il processo parent rilasci gli handle su .venv."""
    if not pid or pid <= 4 or pid == os.getpid():
        return
    scadenza = time.monotonic() + max(0.5, float(timeout_sec))
    while time.monotonic() < scadenza:
        if not _pid_ancora_attivo(pid):
            return
        time.sleep(0.25)


def _rinomina_con_retry(src: str, dst: str, tentativi: int = 12) -> None:
    """Rinomina src in dst riprovando brevemente se Windows rilascia in ritardo file handle."""
    ultimo_err: Exception | None = None
    for i in range(max(1, tentativi)):
        try:
            os.replace(src, dst)
            return
        except Exception as exc:
            ultimo_err = exc
            if i < tentativi - 1:
                time.sleep(0.25)
    if ultimo_err is not None:
        raise ultimo_err


def _rimuovi_readonly_e_riprova(func, path: str, _exc_info) -> None:
    """Rimuove il flag read-only su file/cartelle protetti e ritenta la rimozione."""
    try:
        os.chmod(path, stat.S_IWRITE)
        func(path)
    except Exception:
        pass


def _rimuovi_dir_con_retry(percorso: str, tentativi: int = 10) -> bool:
    """Rimuove una directory gestendo file read-only e brevi lock Windows."""
    if not percorso or not os.path.exists(percorso):
        return True
    kw = (
        {"onexc": _rimuovi_readonly_e_riprova}
        if sys.version_info >= (3, 12)
        else {"onerror": _rimuovi_readonly_e_riprova}
    )
    n_tentativi = max(1, int(tentativi))
    for idx in range(n_tentativi):
        try:
            shutil.rmtree(percorso, **kw)
        except Exception:
            pass
        if not os.path.exists(percorso):
            return True
        if idx < n_tentativi - 1:
            time.sleep(0.25)
    return not os.path.exists(percorso)


def _percorso_backup_venv(base_dir: str) -> str:
    """Restituisce un percorso di backup fuori dal repo sullo stesso drive, con fallback a .venv.bak."""
    temp_dir = tempfile.gettempdir()
    base_drive = os.path.splitdrive(os.path.abspath(base_dir))[0].lower()
    temp_drive = os.path.splitdrive(os.path.abspath(temp_dir))[0].lower()
    if base_drive and base_drive == temp_drive:
        return os.path.join(temp_dir, f"pc_agent_ai_venv_bak_{os.getpid()}")
    return os.path.join(base_dir, ".venv.bak")


def pulisci_backup_venv_residuo(base_dir: str = BASE_DIR) -> bool:
    """Rimuove eventuale .venv.bak residuo nel repository se .venv principale è integro."""
    bak_dir = os.path.join(base_dir, ".venv.bak")
    if not os.path.isdir(bak_dir):
        return True
    venv_python = os.path.join(base_dir, ".venv", "Scripts", "python.exe")
    if not os.path.isfile(venv_python):
        return False
    return _rimuovi_dir_con_retry(bak_dir, tentativi=4)


def _ripristina_backup_venv(venv_dir: str, bak_dir: str) -> None:
    """Ripristina il backup -> .venv in caso di fallimento dell'aggiornamento."""
    if os.path.isdir(venv_dir):
        _rimuovi_dir_con_retry(venv_dir, tentativi=6)
    if os.path.isdir(bak_dir):
        try:
            _rinomina_con_retry(bak_dir, venv_dir, tentativi=8)
        except Exception:
            pass


def _avvia_app_da_venv(base_dir: str) -> None:
    """Avvia PC Agent AI dal nuovo ambiente .venv (senza console)."""
    venv_pyw = os.path.join(base_dir, ".venv", "Scripts", "pythonw.exe")
    venv_py = os.path.join(base_dir, ".venv", "Scripts", "python.exe")
    target = venv_pyw if os.path.isfile(venv_pyw) else venv_py
    if not os.path.isfile(target):
        return
    subprocess.Popen(
        [target, "-m", "modules.agent_win11"],
        cwd=base_dir,
        creationflags=NO_WINDOW,
    )


def esegui_upgrade_venv(
    base_dir: str = BASE_DIR,
    wait_pid: int | None = None,
    relaunch: bool = True,
    log_cb=None,
    progress_cb=None,
) -> tuple[bool, str]:
    """Ricrea atomicamente .venv con l'interprete Python corrente, reinstalla le dipendenze e riavvia l'app."""
    venv_dir = os.path.join(base_dir, ".venv")
    bak_dir = _percorso_backup_venv(base_dir)
    repo_bak_dir = os.path.join(base_dir, ".venv.bak")

    def _prog(pct: int, msg: str) -> None:
        if progress_cb:
            progress_cb(pct, msg)
        if log_cb:
            log_cb(msg)

    _prog(10, "Chiusura dell'istanza precedente di PC Agent AI...")
    _attendi_chiusura_pid(wait_pid, timeout_sec=15.0)

    if os.path.isdir(bak_dir):
        _rimuovi_dir_con_retry(bak_dir, tentativi=4)
    if (
        os.path.normcase(os.path.abspath(repo_bak_dir)) != os.path.normcase(os.path.abspath(bak_dir))
        and os.path.isdir(repo_bak_dir)
    ):
        _rimuovi_dir_con_retry(repo_bak_dir, tentativi=4)

    ha_backup = False
    if os.path.isdir(venv_dir):
        _prog(25, "Backup di sicurezza ambiente .venv precedente...")
        try:
            _rinomina_con_retry(venv_dir, bak_dir, tentativi=16)
            ha_backup = True
        except Exception as exc:
            return False, f"Impossibile spostare .venv in corso di aggiornamento: {exc}"

    py_ver = f"{sys.version_info[0]}.{sys.version_info[1]}.{sys.version_info[2]}"
    _prog(45, f"Creazione nuovo .venv con Python {py_ver}...")
    try:
        res = subprocess.run(
            [sys.executable, "-m", "venv", venv_dir],
            capture_output=True,
            text=True,
            timeout=180,
            creationflags=NO_WINDOW,
        )
        if res.returncode != 0:
            err = (res.stderr or res.stdout or "errore venv").strip()
            if ha_backup:
                _ripristina_backup_venv(venv_dir, bak_dir)
            return False, f"Creazione nuovo .venv fallita (rollback eseguito): {err}"
    except Exception as exc:
        if ha_backup:
            _ripristina_backup_venv(venv_dir, bak_dir)
        return False, f"Errore creazione nuovo .venv (rollback eseguito): {exc}"

    _prog(70, "Installazione dipendenze in corso (requirements.txt)...")
    ok_deps, msg_deps = step_installa_dipendenze(base_dir, log_cb=log_cb)
    if not ok_deps:
        if ha_backup:
            _ripristina_backup_venv(venv_dir, bak_dir)
        return False, f"Installazione dipendenze fallita (rollback eseguito): {msg_deps}"

    if ha_backup:
        _rimuovi_dir_con_retry(bak_dir, tentativi=10)

    _prog(95, "Riavvio automatico di PC Agent AI...")
    if relaunch:
        try:
            _avvia_app_da_venv(base_dir)
        except Exception as exc:
            return True, f"Ambiente .venv aggiornato a Python {py_ver}, ma riavvio fallito: {exc}"

    _prog(100, f"Ambiente .venv aggiornato a Python {py_ver}!")
    return True, f"Ambiente .venv aggiornato con Python {py_ver} e app riavviata ●."


def avvia_upgrade_venv_esterno(
    python_exe: str,
    base_dir: str = BASE_DIR,
    wait_pid: int | None = None,
    relaunch: bool = True,
) -> tuple[bool, str]:
    """Avvia l'aggiornamento asincrono di .venv usando un interprete Python esterno a .venv."""
    if not python_exe or not os.path.isfile(python_exe):
        return False, "Interprete Python di destinazione non trovato."
    if _e_dentro_venv(python_exe, base_dir):
        return False, "L'updater .venv deve essere avviato fuori da .venv."

    sib_pyw = os.path.join(os.path.dirname(python_exe), "pythonw.exe")
    launcher = sib_pyw if os.path.isfile(sib_pyw) else python_exe
    cmd = [
        launcher,
        "-m",
        "modules.installer",
        "--upgrade-venv",
        "--wait-pid",
        str(int(wait_pid) if wait_pid is not None else os.getpid()),
    ]
    if not relaunch:
        cmd.append("--no-relaunch")

    try:
        subprocess.Popen(cmd, cwd=base_dir, creationflags=NO_WINDOW)
        return True, "Aggiornamento automatico di .venv e riavvio avviati in background ●."
    except Exception as exc:
        return False, f"Impossibile avviare l'updater esterno di .venv: {exc}"


class UpgradeVenvGUI:
    """Finestra compatta di avanzamento durante l'aggiornamento automatico di .venv."""

    def __init__(
        self,
        root: tk.Tk | tk.Toplevel,
        base_dir: str = BASE_DIR,
        wait_pid: int | None = None,
        relaunch: bool = True,
    ):
        self.root = root
        self.base_dir = base_dir
        self.wait_pid = wait_pid
        self.relaunch = relaunch
        self.root.title(f"PC Agent AI v{APP_VERSION} — Aggiornamento Python")
        self.root.geometry("480x260")
        self.root.configure(bg=InstallerGUI.BG_DARK)

        header = tk.Frame(self.root, bg=InstallerGUI.BG_PANEL, padx=14, pady=10)
        header.pack(fill=tk.X)
        tk.Label(
            header,
            text="Aggiornamento automatico ambiente Python (.venv)",
            font=("Segoe UI", 11, "bold"),
            bg=InstallerGUI.BG_PANEL,
            fg=InstallerGUI.FG_TEXT,
        ).pack(anchor="w")

        footer = tk.Frame(self.root, bg=InstallerGUI.BG_PANEL, padx=14, pady=8)
        footer.pack(side=tk.BOTTOM, fill=tk.X)
        self.btn_chiudi = tk.Button(
            footer, text="Close", width=10, bg="#3a3a3d", fg=InstallerGUI.FG_TEXT,
            relief=tk.FLAT, state=tk.DISABLED, command=self.root.destroy,
        )
        self.btn_chiudi.pack(side=tk.RIGHT)

        body = tk.Frame(self.root, bg=InstallerGUI.BG_DARK, padx=14, pady=10)
        body.pack(fill=tk.BOTH, expand=True)
        self.lbl_stato = tk.Label(
            body, text="Preparazione aggiornamento...", font=("Segoe UI", 9, "bold"),
            bg=InstallerGUI.BG_DARK, fg=InstallerGUI.COLOR_OK, anchor="w",
        )
        self.lbl_stato.pack(fill=tk.X, pady=(0, 6))
        self.progress = ttk.Progressbar(body, mode="determinate", maximum=100, value=0)
        self.progress.pack(fill=tk.X, pady=(0, 8))
        self.log_box = scrolledtext.ScrolledText(
            body, height=6, bg="#141414", fg="#d4d4d4", font=("Consolas", 9),
            relief=tk.FLAT, state=tk.DISABLED,
        )
        self.log_box.pack(fill=tk.BOTH, expand=True)
        self.root.after(120, lambda: threading.Thread(target=self._esegui, daemon=True).start())

    def _scrivi_log(self, msg: str) -> None:
        self.log_box.config(state=tk.NORMAL)
        self.log_box.insert(tk.END, msg + "\n")
        self.log_box.see(tk.END)
        self.log_box.config(state=tk.DISABLED)

    def _esegui(self) -> None:
        ok, msg = esegui_upgrade_venv(
            base_dir=self.base_dir,
            wait_pid=self.wait_pid,
            relaunch=self.relaunch,
            log_cb=lambda m: self.root.after(0, self._scrivi_log, m),
            progress_cb=lambda pct, st: self.root.after(
                0, lambda: (self.progress.configure(value=pct), self.lbl_stato.config(text=st))
            ),
        )

        def _fine() -> None:
            if ok:
                self.root.after(500, self.root.destroy)
            else:
                self.lbl_stato.config(text="Errore aggiornamento (ripristino completato)", fg=InstallerGUI.COLOR_ERR)
                self._scrivi_log(msg)
                self.btn_chiudi.config(state=tk.NORMAL)

        self.root.after(0, _fine)


def esegui_cli(base_dir: str = BASE_DIR) -> int:
    """Modalità fallback da console (--cli o se Tkinter non è disponibile)."""
    print(f"=== PC Agent AI v{APP_VERSION} - Installazione Automatica ===")
    ok, msg = step_crea_venv(base_dir, log_cb=print)
    if not ok:
        print(f"[ERRORE] {msg}")
        return 1
    ok, msg = step_installa_dipendenze(base_dir, log_cb=print)
    if not ok:
        print(f"[ERRORE] {msg}")
        return 1
    step_verifica_lhm(base_dir, log_cb=print)
    ok, msg = step_configura_env(base_dir, log_cb=print)
    if not ok:
        print(f"[ERRORE] {msg}")
        return 1
    step_crea_collegamento_desktop(base_dir, log_cb=print)
    print("\nInstallazione completata!")
    return 0


def _estrai_wait_pid(args: list[str]) -> int | None:
    """Estrae l'eventuale parametro numerico --wait-pid dalla CLI."""
    if "--wait-pid" not in args:
        return None
    idx = args.index("--wait-pid")
    if idx + 1 < len(args) and str(args[idx + 1]).isdigit():
        return int(args[idx + 1])
    return None


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    if "--upgrade-venv" in args:
        wait_pid = _estrai_wait_pid(args)
        relaunch = "--no-relaunch" not in args
        try:
            root = tk.Tk()
        except Exception:
            ok, msg = esegui_upgrade_venv(BASE_DIR, wait_pid=wait_pid, relaunch=relaunch, log_cb=print)
            if not ok:
                print(f"[ERRORE] {msg}")
                return 1
            return 0
        UpgradeVenvGUI(root, base_dir=BASE_DIR, wait_pid=wait_pid, relaunch=relaunch)
        root.mainloop()
        return 0

    if "--cli" in args:
        return esegui_cli(BASE_DIR)

    try:
        root = tk.Tk()
    except Exception:
        return esegui_cli(BASE_DIR)

    InstallerGUI(root, base_dir=BASE_DIR, auto_start=True)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
