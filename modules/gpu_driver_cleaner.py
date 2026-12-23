# Copyright (c) 2026 Elpool95
# SPDX-License-Identifier: MIT

"""Pulizia nativa stile DDU (Display Driver Uninstaller) per driver GPU vecchi e blocco sovrascritture Windows Update."""

import base64
from collections.abc import Callable
import os
import re
import shutil
import subprocess
import winreg

from config.settings import GAMING_STATE_FILE, NO_WINDOW
from modules import state_store

_DISPLAY_CLASS_GUID = "{4d36e968-e325-11ce-bfc1-08002be10318}"
_DISPLAY_CLASS_SUBKEY = rf"SYSTEM\CurrentControlSet\Control\Class\{_DISPLAY_CLASS_GUID}"
_WU_POLICY_SUBKEY = r"SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate"
_DRIVER_SEARCH_SUBKEY = r"SOFTWARE\Microsoft\Windows\CurrentVersion\DriverSearching"
_WU_BLOCK_SNAPSHOT_KEY = "wu_driver_block_snapshot"

_OEM_INF_RE = re.compile(r"^oem\d+\.inf$", re.IGNORECASE)
_GUID_RE = re.compile(r"\{[0-9a-fA-F-]{36}\}")
_DISPLAY_CLASS_NAMES = frozenset({"display", "display adapters", "schermo", "schede video"})

_PNPUTIL_EXE = "pnputil.exe"
_POWERSHELL_EXE = "powershell.exe"
_MODALITA_VALIDE = ("solo_vecchi", "ddu_completo")

_GPU_CACHE_REL_DIRS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("NVIDIA DXCache", ("NVIDIA", "DXCache")),
    ("NVIDIA GLCache", ("NVIDIA", "GLCache")),
    ("NVIDIA OptixCache", ("NVIDIA", "OptixCache")),
    ("DirectX D3DSCache", ("D3DSCache",)),
    ("AMD DxCache", ("AMD", "DxCache")),
    ("AMD GLCache", ("AMD", "GLCache")),
    ("Intel ShaderCache", ("Intel", "ShaderCache")),
)


def _leggi_reg_valore(hive, subkey: str, nome: str):
    """Legge un valore dal Registro Windows restituendo None se assente o inaccessibile."""
    try:
        with winreg.OpenKey(hive, subkey, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, nome)
            return val
    except OSError:
        return None


def _valida_oem_inf(nome: str) -> str | None:
    """Valida rigorosamente il nome pacchetto OEM (es. 'oem42.inf') contro injection."""
    cand = str(nome or "").strip()
    if not _OEM_INF_RE.fullmatch(cand):
        return None
    return cand.lower()


def leggi_driver_gpu_attivi() -> list[dict]:
    """Legge dalla classe Display del Registro i driver GPU attualmente in uso e i relativi InfPath."""
    attivi: list[dict] = []
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _DISPLAY_CLASS_SUBKEY, 0, winreg.KEY_READ) as root:
            idx = 0
            while True:
                try:
                    sub_name = winreg.EnumKey(root, idx)
                except OSError:
                    break
                idx += 1
                if not sub_name.isdigit():
                    continue
                sub_path = f"{_DISPLAY_CLASS_SUBKEY}\\{sub_name}"
                inf_raw = str(_leggi_reg_valore(winreg.HKEY_LOCAL_MACHINE, sub_path, "InfPath") or "").strip()
                inf_norm = _valida_oem_inf(inf_raw)
                desc = str(_leggi_reg_valore(winreg.HKEY_LOCAL_MACHINE, sub_path, "DriverDesc") or "").strip()
                ver = str(_leggi_reg_valore(winreg.HKEY_LOCAL_MACHINE, sub_path, "DriverVersion") or "").strip()
                prov = str(_leggi_reg_valore(winreg.HKEY_LOCAL_MACHINE, sub_path, "ProviderName") or "").strip()
                if not (desc or inf_raw):
                    continue
                attivi.append({
                    "slot": sub_name,
                    "descrizione": desc or "Adattatore video",
                    "provider": prov or "N/D",
                    "versione": ver or "N/D",
                    "inf_path": inf_norm or inf_raw.lower() or "N/D",
                })
    except OSError:
        pass
    return attivi


def _parse_pnputil_blocchi(output: str) -> list[dict]:
    """Analizza l'output di 'pnputil.exe /enum-drivers' in modo indipendente dalla lingua di Windows."""
    blocchi: list[dict] = []
    corrente: dict[str, str] = {}

    def _chiudi_blocco():
        nonlocal corrente
        if not corrente:
            return
        pub = _valida_oem_inf(corrente.get("published_name", ""))
        cls_guid = corrente.get("class_guid", "").lower()
        cls_name = corrente.get("class_name", "").lower()
        is_display = (cls_guid == _DISPLAY_CLASS_GUID) or (cls_name in _DISPLAY_CLASS_NAMES)
        if pub and is_display:
            blocchi.append({
                "published_name": pub,
                "original_name": corrente.get("original_name", "N/D"),
                "provider": corrente.get("provider", "N/D"),
                "class_name": corrente.get("class_name", "Display"),
                "versione": corrente.get("versione", "N/D"),
            })
        corrente = {}

    for raw_line in (output or "").splitlines():
        line = raw_line.strip()
        if not line:
            _chiudi_blocco()
            continue
        if ":" not in line:
            continue
        key_part, val_part = line.split(":", 1)
        k = key_part.strip().lower()
        v = val_part.strip()
        if not v:
            continue

        if _OEM_INF_RE.fullmatch(v) and ("published" in k or "pubblicat" in k or "published_name" not in corrente):
            if "published_name" in corrente:
                _chiudi_blocco()
            corrente["published_name"] = v
        elif "original" in k or "originale" in k:
            corrente["original_name"] = v
        elif "provider" in k or "fornitore" in k:
            corrente["provider"] = v
        elif "guid" in k:
            m = _GUID_RE.search(v)
            if m:
                corrente["class_guid"] = m.group(0)
        elif "class" in k or "classe" in k:
            corrente["class_name"] = v
        elif "version" in k or "versione" in k:
            corrente["versione"] = v

    _chiudi_blocco()
    return blocchi


def _esegui_pnputil_enum() -> str:
    """Esegue 'pnputil.exe /enum-drivers' in sola lettura senza finestre console."""
    try:
        res = subprocess.run(
            [_PNPUTIL_EXE, "/enum-drivers"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            creationflags=NO_WINDOW,
        )
        return res.stdout or ""
    except (OSError, subprocess.SubprocessError):
        return ""


def _scansiona_cache_shader_gpu(local_appdata: str | None = None) -> dict:
    """Calcola lo spazio occupato dalle cache shader GPU in %LOCALAPPDATA% (sola lettura)."""
    base = local_appdata if local_appdata is not None else os.environ.get("LOCALAPPDATA", "")
    if not base or not os.path.isdir(base):
        return {"cartelle": [], "totale_mb": 0.0, "totale_file": 0}

    base_real = os.path.realpath(base)
    cartelle: list[dict] = []
    tot_bytes = 0
    tot_files = 0

    for label, rel_parts in _GPU_CACHE_REL_DIRS:
        target = os.path.realpath(os.path.join(base_real, *rel_parts))
        if not (target == base_real or target.startswith(base_real + os.sep)):
            continue
        if not os.path.isdir(target):
            continue
        size_b = 0
        count_f = 0
        try:
            for root_dir, _dirs, files in os.walk(target):
                for fname in files:
                    fpath = os.path.join(root_dir, fname)
                    try:
                        size_b += os.path.getsize(fpath)
                        count_f += 1
                    except OSError:
                        pass
        except OSError:
            pass
        if count_f > 0 or size_b > 0:
            cartelle.append({
                "nome": label,
                "path": target,
                "file": count_f,
                "mb": round(size_b / (1024 * 1024), 2),
            })
            tot_bytes += size_b
            tot_files += count_f

    return {
        "cartelle": cartelle,
        "totale_mb": round(tot_bytes / (1024 * 1024), 2),
        "totale_file": tot_files,
    }


def stato_blocco_driver_wu() -> dict:
    """Verifica se l'installazione automatica dei driver da Windows Update è bloccata."""
    excl = _leggi_reg_valore(winreg.HKEY_LOCAL_MACHINE, _WU_POLICY_SUBKEY, "ExcludeWUDriversInQualityUpdate")
    search_cfg = _leggi_reg_valore(winreg.HKEY_LOCAL_MACHINE, _DRIVER_SEARCH_SUBKEY, "SearchOrderConfig")
    excl_int = int(excl) if isinstance(excl, int) else None
    search_int = int(search_cfg) if isinstance(search_cfg, int) else None

    wu_policy_bloccata = excl_int == 1
    driver_search_bloccato = search_int == 0
    attivo = wu_policy_bloccata and driver_search_bloccato

    return {
        "attivo": attivo,
        "wu_policy_bloccata": wu_policy_bloccata,
        "driver_search_bloccato": driver_search_bloccato,
        "ExcludeWUDriversInQualityUpdate": excl_int,
        "SearchOrderConfig": search_int,
    }


def imposta_blocco_driver_wu(
    blocca: bool = True,
    state_file: str | None = None,
    is_admin_fn: Callable[[], bool] | None = None,
    esegui_elevato_fn: Callable | None = None,
) -> str:
    """Attiva o ripristina il blocco driver GPU da Windows Update con snapshot reversibile."""
    target_file = state_file or GAMING_STATE_FILE
    stato_corrente = stato_blocco_driver_wu()

    if blocca:
        if stato_corrente["attivo"]:
            return "Blocco driver Windows Update già attivo (ExcludeWUDriversInQualityUpdate=1, SearchOrderConfig=0) ●."
        comandi = [
            f"reg.exe add 'HKLM\\{_WU_POLICY_SUBKEY}' /v ExcludeWUDriversInQualityUpdate /t REG_DWORD /d 1 /f | Out-Null",
            f"reg.exe add 'HKLM\\{_DRIVER_SEARCH_SUBKEY}' /v SearchOrderConfig /t REG_DWORD /d 0 /f | Out-Null",
        ]
    else:
        stato_json = state_store.carica_json_file(target_file)
        snap = stato_json.get(_WU_BLOCK_SNAPSHOT_KEY)
        snap_dict = snap if isinstance(snap, dict) else {}
        orig_excl = snap_dict.get("ExcludeWUDriversInQualityUpdate")
        orig_search = snap_dict.get("SearchOrderConfig")

        comandi = []
        if isinstance(orig_excl, int) and orig_excl in (0, 1):
            comandi.append(
                f"reg.exe add 'HKLM\\{_WU_POLICY_SUBKEY}' /v ExcludeWUDriversInQualityUpdate /t REG_DWORD /d {orig_excl} /f | Out-Null"
            )
        else:
            comandi.append(
                f"reg.exe delete 'HKLM\\{_WU_POLICY_SUBKEY}' /v ExcludeWUDriversInQualityUpdate /f 2>$null | Out-Null"
            )
        orig_search_val = int(orig_search) if isinstance(orig_search, int) and orig_search in (0, 1, 2) else 1
        comandi.append(
            f"reg.exe add 'HKLM\\{_DRIVER_SEARCH_SUBKEY}' /v SearchOrderConfig /t REG_DWORD /d {orig_search_val} /f | Out-Null"
        )

    b64 = base64.b64encode("; ".join(comandi).encode("utf-16-le")).decode("ascii")
    args = ["-NoProfile", "-NonInteractive", "-EncodedCommand", b64]
    param_uac = f"-NoProfile -NonInteractive -EncodedCommand {b64}"

    try:
        if esegui_elevato_fn is not None:
            ok, usato_uac, dettaglio = esegui_elevato_fn(_POWERSHELL_EXE, args, param_uac, timeout=30)
        else:
            ok, usato_uac, dettaglio = state_store.esegui_comando_elevato(
                _POWERSHELL_EXE,
                args,
                param_uac,
                timeout=30,
                is_admin_fn=is_admin_fn,
            )
    except OSError as exc:
        return f"Errore modifica blocco driver Windows Update: {exc}"

    if not ok:
        if usato_uac and dettaglio == "annullato":
            return "Modifica blocco driver Windows Update annullata nella finestra UAC."
        return f"Errore modifica blocco driver Windows Update: {dettaglio or 'comando fallito'}"

    with state_store.transazione_json(target_file):
        stato_json = state_store.carica_json_file(target_file)
        if blocca:
            if _WU_BLOCK_SNAPSHOT_KEY not in stato_json:
                stato_json[_WU_BLOCK_SNAPSHOT_KEY] = {
                    "ExcludeWUDriversInQualityUpdate": stato_corrente["ExcludeWUDriversInQualityUpdate"],
                    "SearchOrderConfig": stato_corrente["SearchOrderConfig"],
                }
            state_store.salva_json_file(target_file, stato_json)
        else:
            stato_json.pop(_WU_BLOCK_SNAPSHOT_KEY, None)
            state_store.salva_json_file(target_file, stato_json, rimuovi_se_vuoto=True)

    tag = "1 UAC" if usato_uac else "Admin, zero UAC"
    if blocca:
        return (
            f"Blocco driver Windows Update attivato ({tag}): Windows Update non sovrascriverà più "
            "i driver GPU ufficiali ●."
        )
    return f"Impostazioni driver Windows Update ripristinate ai valori originali ({tag}) ○."


def scansiona_driver_gpu_store(
    enum_fn: Callable[[], str] | None = None,
    attivi_fn: Callable[[], list[dict]] | None = None,
    cache_fn: Callable[[], dict] | None = None,
    wu_fn: Callable[[], dict] | None = None,
) -> dict:
    """Scansiona Driver Store Windows (pnputil), adattatori GPU attivi, cache shader e blocco WU."""
    attivi = (attivi_fn or leggi_driver_gpu_attivi)()
    inf_attivi = {d["inf_path"].lower() for d in attivi if _valida_oem_inf(d.get("inf_path", ""))}

    raw_out = (enum_fn or _esegui_pnputil_enum)()
    pacchetti = _parse_pnputil_blocchi(raw_out)
    for pkg in pacchetti:
        pkg["attivo"] = pkg["published_name"].lower() in inf_attivi

    vecchi = [p for p in pacchetti if not p["attivo"]]
    attivi_store = [p for p in pacchetti if p["attivo"]]
    cache_info = (cache_fn or _scansiona_cache_shader_gpu)()
    wu_info = (wu_fn or stato_blocco_driver_wu)()

    righe = [
        f"Adattatori GPU attivi ({len(attivi)}):",
    ]
    for ad in attivi:
        righe.append(
            f"  - {ad['descrizione']} | Driver {ad['versione']} ({ad['provider']}) | INF: {ad['inf_path']}"
        )
    righe.append(
        f"Driver Store Display: {len(pacchetti)} pacchetti totali "
        f"({len(attivi_store)} attivi, {len(vecchi)} vecchi/inutilizzati)."
    )
    if vecchi:
        for v in vecchi:
            righe.append(
                f"  - [VECCHIO] {v['published_name']} ({v['original_name']}) | "
                f"{v['provider']} v{v['versione']}"
            )
    righe.append(
        f"Cache Shader GPU: {cache_info['totale_mb']} MB in {cache_info['totale_file']} file."
    )
    righe.append(
        "Blocco driver Windows Update: "
        + ("ATTIVO ● (protetto da sovrascritture)" if wu_info["attivo"] else "DISATTIVO ○ (rischio sovrascrittura WU)")
    )

    return {
        "ok": True,
        "adattatori_attivi": attivi,
        "pacchetti_store": pacchetti,
        "pacchetti_attivi": attivi_store,
        "pacchetti_vecchi": vecchi,
        "cache_shader": cache_info,
        "blocco_wu": wu_info,
        "riepilogo": "\n".join(righe),
    }


def _pulisci_cache_shader_locale(local_appdata: str | None = None) -> tuple[int, float]:
    """Elimina i file nelle cache shader GPU utente ignorando i file bloccati in uso."""
    base = local_appdata if local_appdata is not None else os.environ.get("LOCALAPPDATA", "")
    if not base or not os.path.isdir(base):
        return 0, 0.0

    base_real = os.path.realpath(base)
    eliminati = 0
    bytes_liberati = 0

    for _label, rel_parts in _GPU_CACHE_REL_DIRS:
        target = os.path.realpath(os.path.join(base_real, *rel_parts))
        if not (target == base_real or target.startswith(base_real + os.sep)):
            continue
        if not os.path.isdir(target):
            continue
        for root_dir, dirs, files in os.walk(target, topdown=False):
            for fname in files:
                fpath = os.path.join(root_dir, fname)
                try:
                    sz = os.path.getsize(fpath)
                    os.unlink(fpath)
                    eliminati += 1
                    bytes_liberati += sz
                except OSError:
                    pass
            for dname in dirs:
                dpath = os.path.join(root_dir, dname)
                try:
                    shutil.rmtree(dpath, ignore_errors=True)
                except OSError:
                    pass

    return eliminati, round(bytes_liberati / (1024 * 1024), 2)


def pulisci_driver_vecchi_gpu(
    modalita: str = "solo_vecchi",
    includi_cache_shader: bool = True,
    blocca_wu: bool = True,
    scan_fn: Callable[[], dict] | None = None,
    local_appdata: str | None = None,
    state_file: str | None = None,
    is_admin_fn: Callable[[], bool] | None = None,
    esegui_elevato_fn: Callable | None = None,
) -> dict:
    """Pulisce in modo nativo (pnputil + cache shader + blocco WU) i driver GPU vecchi o completi."""
    mod = str(modalita or "solo_vecchi").strip().lower()
    if mod not in _MODALITA_VALIDE:
        return {
            "ok": False,
            "messaggio": f"Modalità pulizia GPU non valida: '{modalita}'. Usa 'solo_vecchi' o 'ddu_completo'.",
        }

    scan = (scan_fn or scansiona_driver_gpu_store)()
    if mod == "solo_vecchi":
        target_pkgs = list(scan.get("pacchetti_vecchi") or [])
    else:
        target_pkgs = list(scan.get("pacchetti_store") or [])

    oem_validi: list[str] = []
    for pkg in target_pkgs:
        oem = _valida_oem_inf(pkg.get("published_name", ""))
        if oem and oem not in oem_validi:
            oem_validi.append(oem)

    comandi_ps: list[str] = []
    for oem in oem_validi:
        if mod == "ddu_completo":
            comandi_ps.append(f"pnputil.exe /delete-driver {oem} /uninstall /force | Out-Null")
        else:
            comandi_ps.append(f"pnputil.exe /delete-driver {oem} | Out-Null")

    wu_info = scan.get("blocco_wu") or stato_blocco_driver_wu()
    attiva_wu_ora = bool(blocca_wu and not wu_info.get("attivo"))
    if attiva_wu_ora:
        comandi_ps.append(
            f"reg.exe add 'HKLM\\{_WU_POLICY_SUBKEY}' /v ExcludeWUDriversInQualityUpdate /t REG_DWORD /d 1 /f | Out-Null"
        )
        comandi_ps.append(
            f"reg.exe add 'HKLM\\{_DRIVER_SEARCH_SUBKEY}' /v SearchOrderConfig /t REG_DWORD /d 0 /f | Out-Null"
        )

    usato_uac = False
    if comandi_ps:
        b64 = base64.b64encode("; ".join(comandi_ps).encode("utf-16-le")).decode("ascii")
        args = ["-NoProfile", "-NonInteractive", "-EncodedCommand", b64]
        param_uac = f"-NoProfile -NonInteractive -EncodedCommand {b64}"
        try:
            if esegui_elevato_fn is not None:
                ok, usato_uac, dettaglio = esegui_elevato_fn(_POWERSHELL_EXE, args, param_uac, timeout=90)
            else:
                ok, usato_uac, dettaglio = state_store.esegui_comando_elevato(
                    _POWERSHELL_EXE,
                    args,
                    param_uac,
                    timeout=90,
                    is_admin_fn=is_admin_fn,
                )
        except OSError as exc:
            return {"ok": False, "messaggio": f"Errore durante la pulizia driver GPU: {exc}"}

        if not ok:
            if usato_uac and dettaglio == "annullato":
                return {"ok": False, "messaggio": "Pulizia driver GPU annullata nella finestra UAC."}
            return {"ok": False, "messaggio": f"Errore durante la pulizia driver GPU: {dettaglio or 'comando fallito'}"}

        if attiva_wu_ora:
            target_file = state_file or GAMING_STATE_FILE
            with state_store.transazione_json(target_file):
                stato_json = state_store.carica_json_file(target_file)
                if _WU_BLOCK_SNAPSHOT_KEY not in stato_json:
                    stato_json[_WU_BLOCK_SNAPSHOT_KEY] = {
                        "ExcludeWUDriversInQualityUpdate": wu_info.get("ExcludeWUDriversInQualityUpdate"),
                        "SearchOrderConfig": wu_info.get("SearchOrderConfig"),
                    }
                    state_store.salva_json_file(target_file, stato_json)

    file_cache_rimossi = 0
    mb_cache_liberati = 0.0
    if includi_cache_shader:
        file_cache_rimossi, mb_cache_liberati = _pulisci_cache_shader_locale(local_appdata=local_appdata)

    parti: list[str] = []
    if oem_validi:
        tag = "1 UAC" if usato_uac else "Admin, zero UAC"
        parti.append(f"rimossi {len(oem_validi)} pacchetti driver GPU ({', '.join(oem_validi)}) [{tag}]")
    else:
        parti.append("nessun vecchio pacchetto driver GPU nel Driver Store")

    if includi_cache_shader:
        parti.append(f"cache shader GPU pulita ({file_cache_rimossi} file, {mb_cache_liberati} MB)")

    if attiva_wu_ora:
        parti.append("blocco driver Windows Update attivato ●")
    elif blocca_wu and wu_info.get("attivo"):
        parti.append("blocco driver Windows Update già attivo ●")

    nota_riavvio = (
        " Riavvia il PC e installa il driver GPU ufficiale scaricato."
        if mod == "ddu_completo" and oem_validi
        else ""
    )
    return {
        "ok": True,
        "modalita": mod,
        "pacchetti_rimossi": oem_validi,
        "cache_file_rimossi": file_cache_rimossi,
        "cache_mb_liberati": mb_cache_liberati,
        "blocco_wu_attivato": attiva_wu_ora,
        "messaggio": "Pulizia driver GPU completata: " + "; ".join(parti) + "." + nota_riavvio,
    }
