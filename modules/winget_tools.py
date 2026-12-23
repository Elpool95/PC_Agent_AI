# Copyright (c) 2026 Elpool95
# SPDX-License-Identifier: MIT
"""Gestione aggiornamenti app/runtime e debloat UWP sicuro tramite Microsoft Winget."""

import json
import re
import shutil
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request

from config.settings import NO_WINDOW

_WINGET_ID_RE = re.compile(r"^[A-Za-z0-9._\-+]{2,128}$")
_NVD_CVE_API_URL = "https://services.nvd.nist.gov/rest/json/cves/2.0"
_NVD_CACHE_TTL_SEC = 900.0
_MAX_ONLINE_CVE_CHECKS = 5
_NVD_CACHE: dict[str, tuple[float, list[dict]]] = {}

# Database locale di fallback per CVE note su app Winget diffuse (usato anche offline)
_LOCAL_WINGET_CVE_DB: dict[str, list[dict]] = {
    "7zip.7zip": [
        {
            "id": "CVE-2025-0411",
            "severity": "HIGH",
            "cvss": 7.0,
            "end_exc": "24.09",
            "summary": "Bypass Mark-of-the-Web (MotW) su archivi annidati in 7-Zip.",
        },
        {
            "id": "CVE-2024-11477",
            "severity": "HIGH",
            "cvss": 7.8,
            "end_exc": "24.07",
            "summary": "Integer underflow Zstandard con possibile esecuzione di codice.",
        },
    ],
    "git.git": [
        {
            "id": "CVE-2024-50349",
            "severity": "HIGH",
            "cvss": 7.5,
            "end_exc": "2.47.1",
            "summary": "Rischio di esecuzione codice durante clone ricorsivo su symlink.",
        },
    ],
    "videolan.vlc": [
        {
            "id": "CVE-2024-46461",
            "severity": "HIGH",
            "cvss": 7.8,
            "end_exc": "3.0.21",
            "summary": "Integer overflow nel demuxer MMS di VLC Media Player.",
        },
    ],
    "curl.curl": [
        {
            "id": "CVE-2024-7264",
            "severity": "HIGH",
            "cvss": 7.5,
            "end_exc": "8.9.1",
            "summary": "Accesso out-of-bounds nel parser ASN.1 di libcurl.",
        },
    ],
    "putty.putty": [
        {
            "id": "CVE-2024-31497",
            "severity": "CRITICAL",
            "cvss": 9.8,
            "end_exc": "0.81",
            "summary": "Recupero chiave privata ECDSA P-521 tramite nonce bias.",
        },
    ],
    "notepad++.notepad++": [
        {
            "id": "CVE-2023-40031",
            "severity": "HIGH",
            "cvss": 7.8,
            "end_exc": "8.5.7",
            "summary": "Buffer overflow in UTF16-to-UTF8 conversion.",
        },
    ],
}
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


def _parse_version_tuple(version_str: str) -> tuple[int, ...]:
    """Estrae una tupla numerica confrontabile da una stringa di versione (es. '24.08' -> (24, 8))."""
    raw = str(version_str or "").strip()
    if not raw or raw.lower() in ("unknown", "sconosciuto", "n/a", "<", ">"):
        return ()
    # Evita falsi positivi su marker non confrontabili tipo '< 24.08'
    if raw.startswith("<") or raw.startswith(">"):
        return ()
    parts = re.findall(r"\d+", raw)
    if not parts:
        return ()
    return tuple(int(p) for p in parts[:6])


def _compare_versions(v1: str, v2: str) -> int | None:
    """Confronta due versioni: -1 se v1 < v2, 0 se uguali, 1 se v1 > v2, None se non confrontabili."""
    t1 = _parse_version_tuple(v1)
    t2 = _parse_version_tuple(v2)
    if not t1 or not t2:
        return None
    max_len = max(len(t1), len(t2))
    p1 = t1 + (0,) * (max_len - len(t1))
    p2 = t2 + (0,) * (max_len - len(t2))
    if p1 < p2:
        return -1
    if p1 > p2:
        return 1
    return 0


def _versione_affetta_tra(
    versione_inst: str,
    versione_disp: str,
    start_inc: str = "",
    end_exc: str = "",
    end_inc: str = "",
) -> bool:
    """Verifica se la versione installata rientra nell'intervallo vulnerabile e la disponibile la supera."""
    if not _parse_version_tuple(versione_inst):
        return False
    if start_inc:
        cmp_start = _compare_versions(versione_inst, start_inc)
        if cmp_start is None or cmp_start < 0:
            return False
    if end_exc:
        cmp_end = _compare_versions(versione_inst, end_exc)
        if cmp_end is None or cmp_end >= 0:
            return False
        if _parse_version_tuple(versione_disp):
            cmp_disp = _compare_versions(versione_disp, end_exc)
            if cmp_disp is not None and cmp_disp < 0:
                return False
        return True
    if end_inc:
        cmp_end = _compare_versions(versione_inst, end_inc)
        if cmp_end is None or cmp_end > 0:
            return False
        if _parse_version_tuple(versione_disp):
            cmp_disp = _compare_versions(versione_disp, end_inc)
            if cmp_disp is not None and cmp_disp <= 0:
                return False
        return True
    return False


def _estrai_cvss_nvd(cve_obj: dict) -> tuple[str, float | None]:
    """Estrae severità e punteggio CVSS v3.1/v3.0 da un record CVE NVD 2.0."""
    metrics = cve_obj.get("metrics") or {}
    for key in ("cvssMetricV31", "cvssMetricV30"):
        entries = metrics.get(key) or []
        if entries and isinstance(entries[0], dict):
            data = entries[0].get("cvssData") or {}
            sev = str(data.get("baseSeverity") or "MEDIUM").upper()
            score = data.get("baseScore")
            return sev, float(score) if isinstance(score, (int, float)) else None
    return "UNKNOWN", None


def _query_nvd_cves(keyword: str, timeout: float = 3.5) -> list[dict]:
    """Interroga l'API pubblica NVD 2.0 con cache in memoria e timeout breve."""
    kw = re.sub(r"[^A-Za-z0-9._\-\s]", " ", str(keyword or "")).strip()
    if len(kw) < 3:
        return []
    now = time.monotonic()
    cached = _NVD_CACHE.get(kw.lower())
    if cached and (now - cached[0]) < _NVD_CACHE_TTL_SEC:
        return cached[1]

    qs = urllib.parse.urlencode({"keywordSearch": kw, "resultsPerPage": "8"})
    url = f"{_NVD_CVE_API_URL}?{qs}"
    if not url.startswith("https://services.nvd.nist.gov/"):
        return []

    req = urllib.request.Request(
        url,
        headers={"User-Agent": "PC_Agent_AI/1.0", "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # nosec B310
            payload = json.loads(resp.read().decode("utf-8", errors="ignore"))
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError):
        return []

    vulns = payload.get("vulnerabilities") or []
    parsed: list[dict] = []
    for item in vulns:
        cve_obj = (item or {}).get("cve") or {}
        cve_id = str(cve_obj.get("id") or "").strip()
        if not cve_id:
            continue
        sev, score = _estrai_cvss_nvd(cve_obj)
        descs = cve_obj.get("descriptions") or []
        summary = ""
        for d in descs:
            if (d or {}).get("lang") == "en":
                summary = str(d.get("value") or "").strip()[:140]
                break
        ranges: list[dict] = []
        for cfg in cve_obj.get("configurations") or []:
            for node in (cfg or {}).get("nodes") or []:
                for match in (node or {}).get("cpeMatch") or []:
                    if not match.get("vulnerable", True):
                        continue
                    end_exc = str(match.get("versionEndExcluding") or "").strip()
                    end_inc = str(match.get("versionEndIncluding") or "").strip()
                    start_inc = str(match.get("versionStartIncluding") or "").strip()
                    if end_exc or end_inc:
                        ranges.append({
                            "start_inc": start_inc,
                            "end_exc": end_exc,
                            "end_inc": end_inc,
                        })
        parsed.append({
            "id": cve_id,
            "severity": sev,
            "cvss": score,
            "summary": summary,
            "ranges": ranges,
        })

    _NVD_CACHE[kw.lower()] = (now, parsed)
    return parsed


def verifica_cve_pacchetto_winget(
    pkg_id: str,
    nome: str,
    versione: str,
    disponibile: str,
    online: bool = True,
) -> list[dict]:
    """Verifica se tra `versione` installata e `disponibile` risultano CVE note."""
    trovate: list[dict] = []
    seen_ids: set[str] = set()

    for adv in _LOCAL_WINGET_CVE_DB.get(str(pkg_id or "").lower(), []):
        if _versione_affetta_tra(
            versione,
            disponibile,
            start_inc=adv.get("start_inc", ""),
            end_exc=adv.get("end_exc", ""),
            end_inc=adv.get("end_inc", ""),
        ):
            cve_id = adv["id"]
            if cve_id not in seen_ids:
                seen_ids.add(cve_id)
                trovate.append({
                    "id": cve_id,
                    "severity": adv.get("severity", "HIGH"),
                    "cvss": adv.get("cvss"),
                    "fixed_in": adv.get("end_exc") or disponibile,
                    "summary": adv.get("summary", ""),
                    "source": "local",
                })

    if online and _parse_version_tuple(versione):
        # Usa il nome prodotto (o il segmento finale dell'ID Winget) come keyword NVD
        kw = str(nome or "").split("(")[0].strip()
        if len(kw) < 3 and "." in str(pkg_id or ""):
            kw = pkg_id.split(".")[-1]
        for rec in _query_nvd_cves(kw):
            cve_id = rec["id"]
            if cve_id in seen_ids:
                continue
            for rng in rec.get("ranges") or []:
                if _versione_affetta_tra(
                    versione,
                    disponibile,
                    start_inc=rng.get("start_inc", ""),
                    end_exc=rng.get("end_exc", ""),
                    end_inc=rng.get("end_inc", ""),
                ):
                    seen_ids.add(cve_id)
                    trovate.append({
                        "id": cve_id,
                        "severity": rec.get("severity", "UNKNOWN"),
                        "cvss": rec.get("cvss"),
                        "fixed_in": rng.get("end_exc") or disponibile,
                        "summary": rec.get("summary", ""),
                        "source": "nvd",
                    })
                    break
    return trovate


def elenca_aggiornamenti_winget(check_cve: bool = True) -> dict:
    """Restituisce la lista degli aggiornamenti disponibili via winget evidenziando runtime gaming e CVE."""
    if not winget_disponibile():
        return {
            "disponibile": False,
            "errore": "winget non installato.",
            "aggiornamenti": [],
            "cve_total": 0,
            "pacchetti_con_cve": 0,
        }
    rc, out = _esegui_winget(
        ["upgrade", "--include-unknown", "--accept-source-agreements"],
        timeout=30,
    )
    if rc not in (0, -1978335189):  # 0x8A15002B = no applicable update found
        # Alcune versioni restituiscono rc != 0 anche con lista parziale valida: parsiamo comunque
        pacchetti = _parse_righe_winget_upgrade(out)
        if not pacchetti and rc < 0:
            return {
                "disponibile": True,
                "errore": out,
                "aggiornamenti": [],
                "cve_total": 0,
                "pacchetti_con_cve": 0,
            }
    else:
        pacchetti = _parse_righe_winget_upgrade(out)

    online_budget = _MAX_ONLINE_CVE_CHECKS
    cve_total = 0
    pacchetti_con_cve = 0
    for p in pacchetti[:35]:
        if check_cve:
            use_online = online_budget > 0 and bool(_parse_version_tuple(p.get("versione", "")))
            if use_online:
                online_budget -= 1
            cves = verifica_cve_pacchetto_winget(
                p["id"],
                p["nome"],
                p["versione"],
                p["disponibile"],
                online=use_online,
            )
        else:
            cves = []
        p["cves"] = cves
        p["cve_count"] = len(cves)
        if cves:
            pacchetti_con_cve += 1
            cve_total += len(cves)

    runtime_count = sum(1 for p in pacchetti if p["runtime_gaming"])
    return {
        "disponibile": True,
        "totale": len(pacchetti),
        "runtime_gaming": runtime_count,
        "cve_total": cve_total,
        "pacchetti_con_cve": pacchetti_con_cve,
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
