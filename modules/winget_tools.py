# Copyright (c) 2026 Elpool95
# SPDX-License-Identifier: MIT
"""Gestione aggiornamenti app/runtime e debloat UWP sicuro tramite Microsoft Winget."""

import re
import shutil
import subprocess

from config.settings import NO_WINDOW

_WINGET_ID_RE = re.compile(r"^[A-Za-z0-9._\-+]{2,128}$")
_RUNTIME_KEYWORDS = (
    "vcredist",
    "visual c++",
    "dotnet",
    ".net",
    "directx",
    "vulkan",
    "nvidia",
    "amd",
    "openal",
    "physx",
)

# Allowlist curata di app UWP preinstallate rimovibili in sicurezza senza intaccare Store, Defender o driver
WINGET_DEBLOAT_ALLOWLIST: dict[str, str] = {
    "Microsoft.BingNews_8wekyb3d8bbwe": "Microsoft News",
    "Microsoft.BingWeather_8wekyb3d8bbwe": "Meteo (Bing Weather)",
    "Microsoft.BingSearch_8wekyb3d8bbwe": "Bing Search UWP",
    "Clipchamp.Clipchamp_yxz26nhyzhsrt": "Microsoft Clipchamp",
    "Microsoft.MicrosoftSolitaireCollection_8wekyb3d8bbwe": "Microsoft Solitaire Collection",
    "Microsoft.GetHelp_8wekyb3d8bbwe": "Richiesta supporto (Get Help)",
    "Microsoft.Getstarted_8wekyb3d8bbwe": "Suggerimenti (Get Started)",
    "Microsoft.WindowsFeedbackHub_8wekyb3d8bbwe": "Hub di Feedback",
    "Microsoft.549981C3F5F10_8wekyb3d8bbwe": "Cortana",
    "Microsoft.Copilot_8wekyb3d8bbwe": "Microsoft Copilot UWP",
    "Microsoft.People_8wekyb3d8bbwe": "Contatti (Microsoft People)",
    "Microsoft.Todos_8wekyb3d8bbwe": "Microsoft To Do",
    "Microsoft.ZuneVideo_8wekyb3d8bbwe": "Film e TV",
    "Microsoft.ZuneMusic_8wekyb3d8bbwe": "Lettore multimediale / Groove",
}


def winget_disponibile() -> bool:
    """Verifica se winget.exe è disponibile nel PATH di Windows."""
    return bool(shutil.which("winget"))


def _esegui_winget(args: list[str], timeout: int = 30) -> tuple[int, str]:
    """Esegue winget in modo sicuro (no shell=True, timeout esplicito, encoding UTF-8)."""
    if not winget_disponibile():
        return -1, "winget non trovato sul sistema."
    try:
        proc = subprocess.run(
            ["winget", *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="ignore",
            timeout=timeout,
            creationflags=NO_WINDOW,
        )
        out = (proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")
        return proc.returncode, out.strip()
    except subprocess.TimeoutExpired:
        return -2, f"Timeout durante l'esecuzione di winget ({timeout}s)."
    except OSError as exc:
        return -3, f"Errore esecuzione winget: {exc}"


def _parse_righe_winget_upgrade(output: str) -> list[dict]:
    """Estrae i pacchetti aggiornabili dall'output tabellare di `winget upgrade`."""
    pacchetti: list[dict] = []
    for raw in (output or "").splitlines():
        line = raw.strip()
        if not line or line.startswith("-") or line.startswith("Name ") or line.startswith("Nome "):
            continue
        # Le righe tabellari di winget hanno colonne separate da 2+ spazi
        cols = re.split(r"\s{2,}", line)
        if len(cols) < 4:
            continue
        nome, pkg_id = cols[0].strip(), cols[1].strip()
        if not _WINGET_ID_RE.match(pkg_id):
            continue
        versione = cols[2].strip()
        disponibile = cols[3].strip()
        low = f"{nome} {pkg_id}".lower()
        is_runtime = any(kw in low for kw in _RUNTIME_KEYWORDS)
        pacchetti.append({
            "nome": nome,
            "id": pkg_id,
            "versione": versione,
            "disponibile": disponibile,
            "runtime_gaming": is_runtime,
        })
    return pacchetti


def elenca_aggiornamenti_winget() -> dict:
    """Restituisce la lista degli aggiornamenti disponibili via winget evidenziando i runtime gaming."""
    if not winget_disponibile():
        return {"disponibile": False, "errore": "winget non installato.", "aggiornamenti": []}
    rc, out = _esegui_winget(
        ["upgrade", "--include-unknown", "--accept-source-agreements"],
        timeout=30,
    )
    if rc not in (0, -1978335189):  # 0x8A15002B = no applicable update found
        # Alcune versioni restituiscono rc != 0 anche con lista parziale valida: parsiamo comunque
        pacchetti = _parse_righe_winget_upgrade(out)
        if not pacchetti and rc < 0:
            return {"disponibile": True, "errore": out, "aggiornamenti": []}
    else:
        pacchetti = _parse_righe_winget_upgrade(out)

    runtime_count = sum(1 for p in pacchetti if p["runtime_gaming"])
    return {
        "disponibile": True,
        "totale": len(pacchetti),
        "runtime_gaming": runtime_count,
        "aggiornamenti": pacchetti[:35],
    }


def aggiorna_app_winget(package_id: str = "") -> str:
    """Aggiorna un pacchetto specifico (validato) oppure tutte le app/runtime tramite winget."""
    if not winget_disponibile():
        return "winget non è disponibile su questo sistema."
    target = str(package_id or "").strip()
    if not target or target.lower() == "all":
        rc, out = _esegui_winget(
            ["upgrade", "--all", "--silent", "--accept-package-agreements", "--accept-source-agreements"],
            timeout=180,
        )
        if rc == 0:
            return "Aggiornamento completo via winget completato con successo ●."
        return f"Aggiornamento winget terminato (codice {rc}): {out[-300:]}"

    if not _WINGET_ID_RE.match(target):
        return f"ID pacchetto winget non valido: '{target}'."

    rc, out = _esegui_winget(
        ["upgrade", "--id", target, "-e", "--silent", "--accept-package-agreements", "--accept-source-agreements"],
        timeout=120,
    )
    if rc == 0:
        return f"Pacchetto '{target}' aggiornato tramite winget ●."
    return f"Aggiornamento '{target}' non riuscito (codice {rc}): {out[-300:]}"


def elenca_bloatware_installato() -> list[dict]:
    """Rileva quali app UWP della allowlist di debloat sicuro risultano installate tramite winget list."""
    if not winget_disponibile():
        return []
    _, out = _esegui_winget(["list", "--accept-source-agreements"], timeout=25)
    trovati: list[dict] = []
    for pkg_id, label in WINGET_DEBLOAT_ALLOWLIST.items():
        if pkg_id.lower() in out.lower():
            trovati.append({"id": pkg_id, "nome": label})
    return trovati


def rimuovi_bloatware_winget(package_id: str) -> str:
    """Disinstalla un'app UWP esclusivamente se presente nella allowlist curata WINGET_DEBLOAT_ALLOWLIST."""
    target = str(package_id or "").strip()
    if target not in WINGET_DEBLOAT_ALLOWLIST:
        return (
            f"Rimozione bloccata: '{target}' non è nella allowlist di debloat sicuro "
            "(WINGET_DEBLOAT_ALLOWLIST)."
        )
    rc, out = _esegui_winget(
        ["uninstall", "--id", target, "-e", "--silent", "--accept-source-agreements"],
        timeout=60,
    )
    label = WINGET_DEBLOAT_ALLOWLIST[target]
    if rc == 0:
        return f"Bloatware '{label}' ({target}) rimosso tramite winget ●."
    return f"Rimozione '{label}' non riuscita (codice {rc}): {out[-300:]}"
