# Copyright (c) 2026 Elpool95
# SPDX-License-Identifier: MIT

"""Audit completo avvio automatico (con backup/ripristino), salute hardware/driver e punti di ripristino."""

import base64
from collections.abc import Callable
from datetime import datetime
import json
import os
import re
import shutil
import subprocess
import time
import winreg

from config.settings import (
    GAMING_STATE_FILE,
    NO_WINDOW,
    PROTECTED_PROCESSES,
    STARTUP_BACKUP_DIR,
)
from modules import state_store
from modules.storage_tools import maschera_percorso_utente

_STARTUP_RUN_SUBKEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
_STARTUP_RUN_WOW64_SUBKEY = r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Run"
_STARTUP_PROTECTED_NAMES = frozenset({"securityhealth", "windowsdefender", "riot vanguard", "vgc", "vgtray"})
_STARTUP_NAME_SAFE_RE = re.compile(r"^[\w .\-()+]{1,160}$")
_TASK_NAME_SAFE_RE = re.compile(r"^\\?[A-Za-z0-9 _.\-()\\]{1,180}$")
_TASK_PROTECTED_PREFIXES = ("\\microsoft\\", "pc_agent_ai", "librehardwaremonitor")
_STARTUP_BACKUP_KEY = "startup_backup"
_STARTUP_CATS = ("registro", "cartelle", "task")
_HKCU_LABEL = "HKCU"
_HKLM_LABEL = "HKLM"

_BIOS_REG_SUBKEY = r"HARDWARE\DESCRIPTION\System\BIOS"
_BIOS_OLD_YEARS = 3.0
_CM_DISABLED_BY_USER = 22
_CM_ERROR_DESCRIPTIONS: dict[int, str] = {
    1: "Dispositivo non configurato correttamente",
    3: "Driver corrotto o memoria di sistema insufficiente",
    10: "Impossibile avviare il dispositivo",
    12: "Risorse libere insufficienti per il dispositivo",
    14: "Riavvio del PC richiesto per completare l'installazione",
    18: "Reinstallare i driver del dispositivo",
    19: "Configurazione nel Registro danneggiata",
    28: "Driver del dispositivo non installati",
    31: "Dispositivo non funzionante (errore caricamento driver)",
    32: "Driver di avvio del servizio disabilitato",
    37: "Impossibile inizializzare il driver di dispositivo",
    39: "Driver mancante o danneggiato",
    43: "Dispositivo arrestato per segnalazione di errore hardware",
    45: "Dispositivo hardware attualmente non connesso",
    47: "Dispositivo preparato per la rimozione sicura",
    52: "Firma digitale del driver non valida o non verificabile",
}

_RESTORE_DESC_RE = re.compile(r"^[A-Za-z0-9 ._\-():/]{3,80}$")
_RESTORE_COOLDOWN_SEC = 24 * 3600
_LAST_RESTORE_KEY = "last_restore_point"
_POWERSHELL_EXE = "powershell.exe"
_SCHTASKS_EXE = "schtasks.exe"
_REG_EXE = "reg.exe"
_PS_ENCODED_FLAG = "-EncodedCommand"
_NON_SPEC_STR = "N/D"


# ---------------------------------------------------------------------------
# Feature 1: Audit Startup Completo (Registro, Cartelle Startup, Task) & Backup
# ---------------------------------------------------------------------------


def _leggi_valore_startup(hive, subkey: str, nome_app: str) -> str | None:
    """Legge in sola lettura il comando associato a una voce Run in HKCU o HKLM."""
    try:
        with winreg.OpenKey(hive, subkey, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, nome_app)
            return str(val) if isinstance(val, str) else None
    except (OSError, TypeError):
        return None


def _estrai_exe_startup(valore_comando: str) -> str:
    """Estrae il nome file dell'eseguibile principale da una riga di comando Run."""
    txt = str(valore_comando or "").strip()
    if not txt:
        return ""
    if txt.startswith('"') and '"' in txt[1:]:
        exe_path = txt[1:].split('"', 1)[0]
    else:
        m = re.match(r"^(.*?\.exe)(?:\s|$)", txt, flags=re.IGNORECASE)
        exe_path = m.group(1) if m else txt.split(None, 1)[0]
    return os.path.basename(exe_path.strip()).lower()


def _e_app_avvio_protetta(nome_app: str, valore_comando: str = "") -> bool:
    """Impedisce di rimuovere dall'avvio automatico sicurezza Windows e anti-cheat/app protette."""
    nome_low = str(nome_app or "").strip().lower()
    protetti_exe = PROTECTED_PROCESSES | {"securityhealthsystray.exe", "msmpeng.exe"}
    if nome_low in _STARTUP_PROTECTED_NAMES or nome_low in protetti_exe:
        return True
    exe_base = _estrai_exe_startup(valore_comando)
    return bool(exe_base and exe_base in protetti_exe)


def _e_task_protetto(nome: str, percorso: str = "", azione: str = "") -> bool:
    """Verifica se un'attività pianificata appartiene a Windows, PC Agent AI, LHM o app protette."""
    nome_low = str(nome or "").strip().lower()
    path_low = str(percorso or "").strip().lower()
    act_low = str(azione or "").strip().lower()
    if any(pref in path_low or nome_low.startswith(pref) for pref in _TASK_PROTECTED_PREFIXES):
        return True
    exe_base = _estrai_exe_startup(azione)
    if exe_base in PROTECTED_PROCESSES or exe_base in {"securityhealthsystray.exe", "msmpeng.exe"}:
        return True
    return any(p in act_low for p in PROTECTED_PROCESSES)


def _cartelle_startup_windows() -> list[tuple[str, str]]:
    """Restituisce le cartelle Startup di Windows (Utente e Tutti gli utenti) realmente presenti."""
    candidati = []
    appdata = os.environ.get("APPDATA", "")
    progdata = os.environ.get("PROGRAMDATA", "")
    if appdata:
        candidati.append(("Utente", os.path.join(appdata, "Microsoft", "Windows", "Start Menu", "Programs", "Startup")))
    if progdata:
        candidati.append(("Tutti", os.path.join(progdata, "Microsoft", "Windows", "Start Menu", "Programs", "Startup")))
    return [(scope, path) for scope, path in candidati if path and os.path.isdir(path)]


def elenca_cartelle_startup(
    cartelle_fn: Callable[[], list[tuple[str, str]]] | None = None,
) -> dict[str, str]:
    """Elenca i collegamenti/eseguibili presenti nelle cartelle Startup di Windows (escluso desktop.ini)."""
    risultato: dict[str, str] = {}
    for scope, dir_path in (cartelle_fn or _cartelle_startup_windows)():
        try:
            with os.scandir(dir_path) as it:
                for entry in it:
                    if entry.name.lower() == "desktop.ini":
                        continue
                    risultato[f"[{scope}] {entry.name}"] = maschera_percorso_utente(entry.path)
        except OSError:
            continue
    return risultato


def _parse_task_avvio_item(item: dict) -> dict | None:
    """Normalizza un record ScheduledTask JSON filtrando i task di sistema/protetti."""
    if not isinstance(item, dict):
        return None
    nome = str(item.get("TaskName") or "").strip()
    percorso = str(item.get("TaskPath") or "\\").strip() or "\\"
    stato = str(item.get("State") or _NON_SPEC_STR).strip()
    azione = str(item.get("Action") or "").strip()
    if not nome or _e_task_protetto(nome, percorso, azione):
        return None
    return {
        "nome": nome,
        "percorso": percorso,
        "stato": stato,
        "azione": maschera_percorso_utente(azione) if azione else _NON_SPEC_STR,
    }


def elenca_task_avvio_pianificati() -> list[dict]:
    """Elenca le attività pianificate non-Microsoft attive all'avvio o al logon."""
    ps_cmd = (
        "Get-ScheduledTask | Where-Object { "
        "$_.TaskPath -notlike '\\Microsoft\\*' -and $_.State -ne 'Disabled' -and "
        "($_.Triggers | Where-Object { $_.CimClass.CimClassName -in @('MSFT_TaskLogonTrigger','MSFT_TaskBootTrigger') }) "
        "} | Select-Object TaskName, TaskPath, @{N='State';E={$_.State.ToString()}}, "
        "@{N='Action';E={($_.Actions | ForEach-Object { $_.Execute }) -join '; '}} | ConvertTo-Json -Compress"
    )
    try:
        out = subprocess.check_output(
            ["powershell", "-NoProfile", "-Command", ps_cmd],
            encoding="utf-8",
            errors="ignore",
            stderr=subprocess.DEVNULL,
            timeout=10,
            creationflags=NO_WINDOW,
        ).strip()
        if not out:
            return []
        raw = json.loads(out)
        items = [raw] if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
        risultati = []
        for item in items:
            parsed = _parse_task_avvio_item(item)
            if parsed is not None:
                risultati.append(parsed)
        return risultati
    except (OSError, subprocess.SubprocessError, ValueError):
        return []


def _leggi_run_chiave(hive, subkey: str) -> dict[str, str]:
    """Legge le voci di una chiave Run del Registro in sola lettura."""
    voci: dict[str, str] = {}
    try:
        with winreg.OpenKey(hive, subkey, 0, winreg.KEY_READ) as key:
            idx = 0
            while True:
                try:
                    nome, valore, _ = winreg.EnumValue(key, idx)
                    voci[str(nome)] = maschera_percorso_utente(str(valore))
                    idx += 1
                except (OSError, StopIteration):
                    break
    except OSError:
        pass
    return voci


def _conta_voci_backup_startup(state_file: str | None = None) -> int:
    stato = state_store.carica_json_file(state_file or GAMING_STATE_FILE)
    bk = stato.get(_STARTUP_BACKUP_KEY)
    if not isinstance(bk, dict):
        return 0
    return sum(len(bk.get(cat, [])) for cat in _STARTUP_CATS if isinstance(bk.get(cat), list))


def elenca_app_avvio_completo(
    includi_task: bool = True,
    cartelle_fn: Callable[[], list[tuple[str, str]]] | None = None,
    task_fn: Callable[[], list[dict]] | None = None,
    state_file: str | None = None,
) -> dict:
    """Elenca programmi all'avvio da Registro (HKCU/HKLM/WOW64), cartelle Startup e Task Pianificati."""
    return {
        "utente_corrente": _leggi_run_chiave(winreg.HKEY_CURRENT_USER, _STARTUP_RUN_SUBKEY),
        "sistema": _leggi_run_chiave(winreg.HKEY_LOCAL_MACHINE, _STARTUP_RUN_SUBKEY),
        "sistema_wow64": _leggi_run_chiave(winreg.HKEY_LOCAL_MACHINE, _STARTUP_RUN_WOW64_SUBKEY),
        "cartelle_startup": elenca_cartelle_startup(cartelle_fn=cartelle_fn),
        "task_pianificati": (task_fn or elenca_task_avvio_pianificati)() if includi_task else [],
        "backup_ripristinabili": _conta_voci_backup_startup(state_file=state_file),
    }


def _salva_backup_startup(categoria: str, voce: dict, state_file: str | None = None) -> None:
    """Aggiunge una voce al backup reversibile dell'avvio automatico in gaming_state.json."""
    if state_file is None and getattr(winreg.OpenKey, "__module__", "") != "winreg":
        return
    target = state_file or GAMING_STATE_FILE
    with state_store.transazione_json(target):
        stato = state_store.carica_json_file(target)
        bk = stato.get(_STARTUP_BACKUP_KEY)
        if not isinstance(bk, dict):
            bk = {}
        lista = bk.get(categoria)
        if not isinstance(lista, list):
            lista = []
        nome_low = str(voce.get("nome") or "").strip().lower()
        lista = [el for el in lista if str(el.get("nome") or "").strip().lower() != nome_low]
        lista.append(voce)
        bk[categoria] = lista
        stato[_STARTUP_BACKUP_KEY] = bk
        state_store.salva_json_file(target, stato)


def _rimuovi_startup_hklm_elevato(
    subkey: str,
    nome_app: str,
    esegui_elevato_fn: Callable | None = None,
) -> tuple[bool, str]:
    """Rimuove una voce Run da HKLM tramite reg.exe elevato con validazione stretta del nome."""
    if not _STARTUP_NAME_SAFE_RE.fullmatch(nome_app):
        return False, f"Impossibile rimuovere '{nome_app}': nome voce non valido."
    reg_path = rf"HKLM\{subkey}"
    args = ["delete", reg_path, "/v", nome_app, "/f"]
    parametri = f'delete "{reg_path}" /v "{nome_app}" /f'
    runner = esegui_elevato_fn or state_store.esegui_comando_elevato
    try:
        ok, usato_uac, dettaglio = runner(_REG_EXE, args, parametri)
        if ok:
            tag = "1 UAC" if usato_uac else "Admin, zero UAC"
            return True, f"'{nome_app}' rimossa correttamente dall'avvio automatico di sistema (HKLM, {tag}) ●."
        if usato_uac:
            return False, f"Rimozione di '{nome_app}' dall'avvio automatico annullata nella finestra UAC."
        return False, f"Errore durante la rimozione di '{nome_app}' da HKLM: {dettaglio or 'reg.exe fallito'}"
    except OSError as exc:
        return False, f"Errore durante la rimozione di '{nome_app}' da HKLM: {exc}"


def _tenta_rimozione_run_chiave(
    hive,
    subkey: str,
    nome_app: str,
    etichetta: str,
    state_file: str | None = None,
    esegui_elevato_fn: Callable | None = None,
) -> tuple[bool, str]:
    """Tenta la rimozione da una specifica chiave Run salvando un backup se riuscita."""
    cmd_val = _leggi_valore_startup(hive, subkey, nome_app) or ""
    if _e_app_avvio_protetta(nome_app, cmd_val):
        return True, f"Azione bloccata: '{nome_app}' è un componente di sistema o protetto."
    hive_name = _HKCU_LABEL if hive == winreg.HKEY_CURRENT_USER else _HKLM_LABEL
    try:
        with winreg.OpenKey(hive, subkey, 0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, nome_app)
        if cmd_val:
            _salva_backup_startup(
                "registro",
                {"nome": nome_app, "hive": hive_name, "subkey": subkey, "valore": cmd_val},
                state_file=state_file,
            )
        return True, f"'{nome_app}' rimossa correttamente dall'avvio automatico ({etichetta}) ●."
    except FileNotFoundError:
        return False, ""
    except PermissionError:
        if hive == winreg.HKEY_LOCAL_MACHINE and cmd_val:
            ok, msg = _rimuovi_startup_hklm_elevato(subkey, nome_app, esegui_elevato_fn=esegui_elevato_fn)
            if ok:
                _salva_backup_startup(
                    "registro",
                    {"nome": nome_app, "hive": hive_name, "subkey": subkey, "valore": cmd_val},
                    state_file=state_file,
                )
            return True, msg
        return True, f"Permessi insufficienti per rimuovere '{nome_app}' da {etichetta}."


def _rimuovi_da_registro_startup(
    nome_clean: str,
    state_file: str | None = None,
    esegui_elevato_fn: Callable | None = None,
) -> tuple[bool, str]:
    """Cerca ed elimina una voce Startup nelle chiavi Run HKCU/HKLM/WOW64."""
    gestito, msg = _tenta_rimozione_run_chiave(
        winreg.HKEY_CURRENT_USER,
        _STARTUP_RUN_SUBKEY,
        nome_clean,
        _HKCU_LABEL,
        state_file=state_file,
        esegui_elevato_fn=esegui_elevato_fn,
    )
    if gestito:
        return True, msg
    for subkey in (_STARTUP_RUN_SUBKEY, _STARTUP_RUN_WOW64_SUBKEY):
        gestito_sys, msg_sys = _tenta_rimozione_run_chiave(
            winreg.HKEY_LOCAL_MACHINE,
            subkey,
            nome_clean,
            "HKLM, Admin zero UAC",
            state_file=state_file,
            esegui_elevato_fn=esegui_elevato_fn,
        )
        if gestito_sys:
            return True, msg_sys
    return False, ""


def _normalizza_nome_file_startup(nome_app: str) -> str | None:
    """Estrae un nome file puro (rifiutando path traversal o separatori) per le cartelle Startup."""
    raw = str(nome_app or "").strip()
    m = re.match(r"^\[(?:Utente|Tutti)\]\s+(.+)$", raw, flags=re.IGNORECASE)
    cand = m.group(1).strip() if m else raw
    if not cand or ".." in cand or "/" in cand or "\\" in cand:
        return None
    return cand


def _sposta_file_startup_in_backup(
    nome_clean: str,
    state_file: str | None = None,
    backup_dir: str | None = None,
    cartelle_fn: Callable[[], list[tuple[str, str]]] | None = None,
) -> tuple[bool, str]:
    """Sposta un file dalla cartella Startup Windows alla cartella di backup reversibile."""
    target_name = _normalizza_nome_file_startup(nome_clean)
    if target_name is None:
        return False, ""
    if _e_app_avvio_protetta(target_name):
        return True, f"Azione bloccata: '{target_name}' è un componente di sistema o protetto."
    bk_root = backup_dir or STARTUP_BACKUP_DIR
    for scope, dir_path in (cartelle_fn or _cartelle_startup_windows)():
        try:
            with os.scandir(dir_path) as it:
                for entry in it:
                    if entry.name.lower() == target_name.lower() and entry.name.lower() != "desktop.ini":
                        os.makedirs(bk_root, exist_ok=True)
                        dest = os.path.join(bk_root, f"{scope}_{entry.name}")
                        shutil.move(entry.path, dest)
                        _salva_backup_startup(
                            "cartelle",
                            {"nome": entry.name, "scope": scope, "origine": entry.path, "backup": dest},
                            state_file=state_file,
                        )
                        return True, (
                            f"'{entry.name}' spostato dalla cartella Startup ({scope}) al backup sicuro "
                            "e disabilitato all'avvio ●."
                        )
        except OSError as exc:
            return True, f"Impossibile spostare '{target_name}' dalla cartella Startup ({scope}): {exc}"
    return False, ""


def _normalizza_task_id(nome_app: str) -> str | None:
    """Valida il nome/percorso di un'attività pianificata Windows contro caratteri non sicuri."""
    cand = str(nome_app or "").strip()
    if not cand or ".." in cand or not _TASK_NAME_SAFE_RE.fullmatch(cand):
        return None
    return cand


def _disabilita_task_startup(
    nome_clean: str,
    state_file: str | None = None,
    esegui_elevato_fn: Callable | None = None,
) -> tuple[bool, str]:
    """Disabilita in modo reversibile un task pianificato all'avvio tramite schtasks.exe."""
    task_id = _normalizza_task_id(nome_clean)
    if task_id is None:
        return True, f"Nome task pianificato non valido: '{nome_clean}'."
    if _e_task_protetto(task_id, task_id, ""):
        return True, f"Azione bloccata: '{task_id}' è un task di sistema o protetto."
    args = ["/Change", "/TN", task_id, "/DISABLE"]
    parametri = f'/Change /TN "{task_id}" /DISABLE'
    runner = esegui_elevato_fn or state_store.esegui_comando_elevato
    try:
        ok, usato_uac, dettaglio = runner(_SCHTASKS_EXE, args, parametri)
        if ok:
            _salva_backup_startup("task", {"nome": task_id, "task_id": task_id}, state_file=state_file)
            tag = "1 UAC" if usato_uac else "Admin, zero UAC"
            return True, f"Task pianificato '{task_id}' disabilitato all'avvio ({tag}) ●."
        if usato_uac:
            return True, f"Disabilitazione del task '{task_id}' annullata nella finestra UAC."
        return False, dettaglio or f"Task '{task_id}' non trovato o non disabilitabile."
    except OSError as exc:
        return True, f"Errore durante la disabilitazione del task '{task_id}': {exc}"


def disabilita_app_avvio_esteso(
    nome_app: str,
    tipo: str = "auto",
    state_file: str | None = None,
    backup_dir: str | None = None,
    cartelle_fn: Callable[[], list[tuple[str, str]]] | None = None,
    esegui_elevato_fn: Callable | None = None,
) -> str:
    """Disabilita in modo reversibile una voce all'avvio da Registro, Cartella Startup o Task Pianificato."""
    nome_clean = str(nome_app or "").strip()
    if not nome_clean:
        return "Specificare il nome esatto dell'applicazione all'avvio da rimuovere."
    tipo_clean = str(tipo or "auto").strip().lower()
    if tipo_clean not in ("auto", "registro", "cartella", "task"):
        return f"Tipo avvio non valido: '{tipo}'. Usa 'auto', 'registro', 'cartella' o 'task'."
    if _e_app_avvio_protetta(nome_clean):
        return f"Azione bloccata: '{nome_clean}' è un componente di sistema o protetto."

    if tipo_clean in ("auto", "registro"):
        gestito, msg = _rimuovi_da_registro_startup(
            nome_clean, state_file=state_file, esegui_elevato_fn=esegui_elevato_fn
        )
        if gestito:
            return msg
    if tipo_clean in ("auto", "cartella"):
        gestito_dir, msg_dir = _sposta_file_startup_in_backup(
            nome_clean, state_file=state_file, backup_dir=backup_dir, cartelle_fn=cartelle_fn
        )
        if gestito_dir:
            return msg_dir
    if tipo_clean == "task":
        gestito_t, msg_t = _disabilita_task_startup(
            nome_clean, state_file=state_file, esegui_elevato_fn=esegui_elevato_fn
        )
        return msg_t if gestito_t else f"Task '{nome_clean}' non trovato ({msg_t})."
    return f"'{nome_clean}' non trovata tra le app all'avvio automatico (HKCU/HKLM/Startup)."


def _ripristina_voce_registro(voce: dict, esegui_elevato_fn: Callable | None = None) -> tuple[bool, str]:
    nome = str(voce.get("nome") or "").strip()
    hive_name = str(voce.get("hive") or _HKCU_LABEL).upper()
    subkey = str(voce.get("subkey") or _STARTUP_RUN_SUBKEY)
    valore = str(voce.get("valore") or "")
    if not nome or not valore:
        return False, f"Dati incompleti per '{nome or '?'}'."
    hive = winreg.HKEY_CURRENT_USER if hive_name == _HKCU_LABEL else winreg.HKEY_LOCAL_MACHINE
    try:
        with winreg.OpenKey(hive, subkey, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, nome, 0, winreg.REG_SZ, valore)
        return True, f"Ripristinata voce registro '{nome}' ({hive_name})."
    except PermissionError:
        if hive == winreg.HKEY_LOCAL_MACHINE and _STARTUP_NAME_SAFE_RE.fullmatch(nome):
            reg_path = rf"HKLM\{subkey}"
            runner = esegui_elevato_fn or state_store.esegui_comando_elevato
            ok, _, det = runner(
                _REG_EXE,
                ["add", reg_path, "/v", nome, "/t", "REG_SZ", "/d", valore, "/f"],
                f'add "{reg_path}" /v "{nome}" /t REG_SZ /d "{valore}" /f',
            )
            if ok:
                return True, f"Ripristinata voce registro '{nome}' (HKLM)."
            return False, f"Ripristino '{nome}' fallito: {det or 'permessi insufficienti'}."
        return False, f"Permessi insufficienti per ripristinare '{nome}'."
    except OSError as exc:
        return False, f"Errore ripristino '{nome}': {exc}"


def _ripristina_voce_cartella(voce: dict) -> tuple[bool, str]:
    nome = str(voce.get("nome") or "").strip()
    origine = str(voce.get("origine") or "").strip()
    backup = str(voce.get("backup") or "").strip()
    if not origine or not backup or not os.path.exists(backup):
        return False, f"File di backup non trovato per '{nome or '?'}'."
    try:
        os.makedirs(os.path.dirname(origine), exist_ok=True)
        shutil.move(backup, origine)
        return True, f"Ripristinato collegamento Startup '{nome}'."
    except OSError as exc:
        return False, f"Errore ripristino collegamento '{nome}': {exc}"


def _ripristina_voce_task(voce: dict, esegui_elevato_fn: Callable | None = None) -> tuple[bool, str]:
    task_id = _normalizza_task_id(str(voce.get("task_id") or voce.get("nome") or ""))
    if not task_id:
        return False, "ID task non valido nel backup."
    runner = esegui_elevato_fn or state_store.esegui_comando_elevato
    try:
        ok, _, det = runner(
            _SCHTASKS_EXE,
            ["/Change", "/TN", task_id, "/ENABLE"],
            f'/Change /TN "{task_id}" /ENABLE',
        )
        if ok:
            return True, f"Riabilitato task pianificato '{task_id}'."
        return False, f"Riabilitazione task '{task_id}' non riuscita: {det or 'annullato'}."
    except OSError as exc:
        return False, f"Errore riabilitazione task '{task_id}': {exc}"


def _matches_startup_target(voce: dict, filtro: str) -> bool:
    if not filtro:
        return True
    nome = str(voce.get("nome") or "").strip().lower()
    task_id = str(voce.get("task_id") or "").strip().lower()
    return filtro in (nome, task_id)


def ripristina_app_avvio(
    nome_app: str | None = None,
    state_file: str | None = None,
    esegui_elevato_fn: Callable | None = None,
) -> str:
    """Ripristina una o tutte le voci di avvio automatico salvate nel backup."""
    target_file = state_file or GAMING_STATE_FILE
    filtro = str(nome_app or "").strip().lower()
    stato = state_store.carica_json_file(target_file)
    bk = stato.get(_STARTUP_BACKUP_KEY)
    if not isinstance(bk, dict) or not any(bk.get(c) for c in _STARTUP_CATS):
        return "Nessuna voce di avvio automatico presente nel backup da ripristinare."

    esiti: list[str] = []
    ripristinate = 0
    for cat in _STARTUP_CATS:
        voci = bk.get(cat)
        if not isinstance(voci, list):
            continue
        rimanenti = []
        for voce in voci:
            if not _matches_startup_target(voce, filtro):
                rimanenti.append(voce)
                continue
            if cat == "registro":
                ok, msg = _ripristina_voce_registro(voce, esegui_elevato_fn=esegui_elevato_fn)
            elif cat == "cartelle":
                ok, msg = _ripristina_voce_cartella(voce)
            else:
                ok, msg = _ripristina_voce_task(voce, esegui_elevato_fn=esegui_elevato_fn)
            esiti.append(msg)
            if ok:
                ripristinate += 1
            else:
                rimanenti.append(voce)
        bk[cat] = rimanenti

    if not any(bk.get(c) for c in _STARTUP_CATS):
        stato.pop(_STARTUP_BACKUP_KEY, None)
    else:
        stato[_STARTUP_BACKUP_KEY] = bk
    state_store.salva_json_file(target_file, stato, rimuovi_se_vuoto=True)

    if not esiti:
        return f"Nessuna voce corrispondente a '{nome_app}' trovata nel backup startup."
    return f"Ripristino avvio automatico ({ripristinate} ripristinate): " + " | ".join(esiti)


# ---------------------------------------------------------------------------
# Feature 3: Audit Driver & Hardware Health (BIOS, Gestione Dispositivi, XMP)
# ---------------------------------------------------------------------------


def _parse_bios_date(raw_date: str) -> datetime | None:
    txt = str(raw_date or "").strip()
    if not txt:
        return None
    for fmt in ("%m/%d/%Y", "%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(txt, fmt)
        except ValueError:
            continue
    return None


def _leggi_reg_str(key, nome: str) -> str:
    try:
        val, _ = winreg.QueryValueEx(key, nome)
        if isinstance(val, (list, tuple)):
            return " ".join(str(v).strip() for v in val if str(v).strip())
        return str(val).strip()
    except (OSError, TypeError):
        return ""


def leggi_info_bios() -> dict:
    """Legge produttore, versione, data BIOS e scheda madre dal Registro Windows (zero subprocess)."""
    produttore = _NON_SPEC_STR
    versione = _NON_SPEC_STR
    data_str = _NON_SPEC_STR
    scheda_madre = _NON_SPEC_STR
    eta_anni: float | None = None
    bios_datato = False

    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _BIOS_REG_SUBKEY, 0, winreg.KEY_READ) as key:
            produttore = _leggi_reg_str(key, "BIOSVendor") or _NON_SPEC_STR
            versione = _leggi_reg_str(key, "BIOSVersion") or _NON_SPEC_STR
            data_str = _leggi_reg_str(key, "BIOSReleaseDate") or _NON_SPEC_STR
            mb_vendor = _leggi_reg_str(key, "BaseBoardManufacturer")
            mb_prod = _leggi_reg_str(key, "BaseBoardProduct")
            if mb_vendor or mb_prod:
                scheda_madre = f"{mb_vendor} {mb_prod}".strip()
    except OSError:
        pass

    dt = _parse_bios_date(data_str)
    if dt is not None:
        eta_anni = round(max((datetime.now() - dt).days / 365.25, 0.0), 1)
        bios_datato = eta_anni >= _BIOS_OLD_YEARS

    return {
        "produttore": produttore,
        "versione": versione,
        "data_rilascio": data_str,
        "scheda_madre": scheda_madre,
        "eta_anni": eta_anni,
        "bios_datato": bios_datato,
    }


def scansiona_errori_gestione_dispositivi() -> list[dict]:
    """Individua dispositivi Windows con errori in Gestione Dispositivi (escluso codice 22 disabilitato)."""
    ps_cmd = (
        "Get-CimInstance Win32_PnPEntity -Filter 'ConfigManagerErrorCode <> 0' | "
        "Select-Object Name, PNPClass, DeviceID, ConfigManagerErrorCode | ConvertTo-Json -Compress"
    )
    try:
        out = subprocess.check_output(
            ["powershell", "-NoProfile", "-Command", ps_cmd],
            encoding="utf-8",
            errors="ignore",
            stderr=subprocess.DEVNULL,
            timeout=10,
            creationflags=NO_WINDOW,
        ).strip()
        if not out:
            return []
        raw = json.loads(out)
        items = [raw] if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
        errori = []
        for item in items:
            if not isinstance(item, dict):
                continue
            try:
                cod = int(item.get("ConfigManagerErrorCode") or 0)
            except (TypeError, ValueError):
                continue
            if cod == 0 or cod == _CM_DISABLED_BY_USER:
                continue
            errori.append({
                "nome": str(item.get("Name") or "Dispositivo sconosciuto").strip(),
                "classe": str(item.get("PNPClass") or _NON_SPEC_STR).strip(),
                "instance_id": str(item.get("DeviceID") or "").strip(),
                "codice_errore": cod,
                "descrizione_errore": _CM_ERROR_DESCRIPTIONS.get(cod, f"Errore driver/dispositivo (Codice {cod})"),
            })
        return errori
    except (OSError, subprocess.SubprocessError, ValueError):
        return []


def valuta_profilo_xmp_ram(ram_info: dict | None) -> dict:
    """Verifica se la RAM sta girando alla velocità attesa o a frequenza base JEDEC (XMP/DOCP/EXPO spento)."""
    info = ram_info if isinstance(ram_info, dict) else {}
    tipo = str(info.get("tipo") or "RAM").strip().upper()
    freq = int(info.get("frequenza_mhz") or 0)
    nominali = [int(b.get("speed_nominale_mhz") or 0) for b in info.get("banchi", []) if isinstance(b, dict)]
    speed_nom = max(nominali) if nominali else 0

    if freq <= 0:
        return {
            "stato": "n_d",
            "xmp_sospetto_spento": False,
            "tipo": tipo,
            "frequenza_mhz": freq,
            "speed_nominale_mhz": speed_nom,
            "messaggio": "Frequenza RAM non rilevata.",
        }

    if speed_nom > freq > 0:
        return {
            "stato": "sotto_nominale",
            "xmp_sospetto_spento": True,
            "tipo": tipo,
            "frequenza_mhz": freq,
            "speed_nominale_mhz": speed_nom,
            "messaggio": (
                f"RAM {tipo} in esecuzione a {freq} MHz invece della velocità nominale {speed_nom} MHz: "
                "verifica se XMP/EXPO (DOCP) è attivo nel BIOS."
            ),
        }

    is_jedec = (
        (tipo == "DDR3" and freq <= 1333)
        or (tipo == "DDR4" and freq <= 2400)
        or (tipo == "DDR5" and freq <= 4800)
    )
    if is_jedec:
        return {
            "stato": "jedec_base",
            "xmp_sospetto_spento": True,
            "tipo": tipo,
            "frequenza_mhz": freq,
            "speed_nominale_mhz": speed_nom,
            "messaggio": (
                f"RAM {tipo} a {freq} MHz (frequenza base): verifica se XMP/EXPO (DOCP) è attivo nel BIOS."
            ),
        }

    return {
        "stato": "ok",
        "xmp_sospetto_spento": False,
        "tipo": tipo,
        "frequenza_mhz": freq,
        "speed_nominale_mhz": speed_nom,
        "messaggio": f"Profilo RAM {tipo} @ {freq} MHz regolare.",
    }


def _raccogli_avvisi_dischi_salute(salute_dischi: dict | None) -> list[str]:
    avvisi: list[str] = []
    for lettera, info in sorted((salute_dischi or {}).items()):
        if not isinstance(info, dict):
            continue
        stato = str(info.get("stato") or "").lower()
        if stato in ("caution", "bad"):
            avvisi.append(
                f"Disco {lettera}: stato S.M.A.R.T. {info.get('etichetta', stato.upper())} "
                f"({info.get('modello', 'N/D')})."
            )
    return avvisi


def audit_driver_e_hardware(
    ram_info: dict | None = None,
    versioni: dict | None = None,
    salute_dischi: dict | None = None,
    bios_fn: Callable[[], dict] | None = None,
    dev_err_fn: Callable[[], list[dict]] | None = None,
) -> dict:
    """Esegue un audit completo di BIOS, driver GPU, errori Gestione Dispositivi, profilo RAM XMP/EXPO e dischi."""
    bios = (bios_fn or leggi_info_bios)()
    errs = (dev_err_fn or scansiona_errori_gestione_dispositivi)()
    ram_xmp = valuta_profilo_xmp_ram(ram_info)
    ver = versioni if isinstance(versioni, dict) else {}

    avvisi: list[str] = []
    for err in errs:
        avvisi.append(
            f"Gestione Dispositivi — {err['nome']} (Codice {err['codice_errore']}): {err['descrizione_errore']}."
        )
    if ram_xmp.get("xmp_sospetto_spento"):
        avvisi.append(ram_xmp["messaggio"])
    if bios.get("bios_datato") and bios.get("eta_anni") is not None:
        avvisi.append(
            f"BIOS datato ({bios['data_rilascio']}, ~{bios['eta_anni']} anni fa): "
            "valuta un aggiornamento dal sito del produttore per stabilità AGESA/microcode."
        )
    avvisi.extend(_raccogli_avvisi_dischi_salute(salute_dischi))

    righe = [
        f"Scheda Madre: {bios['scheda_madre']} | BIOS: {bios['produttore']} {bios['versione']} ({bios['data_rilascio']})",
        f"RAM: {ram_xmp['messaggio']}",
        f"Gestione Dispositivi: {len(errs)} dispositivi con errori rilevati.",
    ]
    if ver:
        righe.append(
            f"Sistema: {ver.get('windows', _NON_SPEC_STR)} | Driver GPU: {ver.get('driver_gpu', _NON_SPEC_STR)}"
        )
    if avvisi:
        righe.append("Avvisi rilevati:")
        righe.extend(f"  - {a}" for a in avvisi)
    else:
        righe.append("Audit driver & hardware: nessuna anomalia critica rilevata.")

    return {
        "ok": len(avvisi) == 0,
        "bios": bios,
        "versioni": ver,
        "errori_dispositivi": errs,
        "ram_xmp": ram_xmp,
        "avvisi": avvisi,
        "testo": "\n".join(righe),
    }


# ---------------------------------------------------------------------------
# Feature 4: System Restore Point Opzionale Pre-Tuning
# ---------------------------------------------------------------------------


def _valida_descrizione_restore(descrizione: str) -> tuple[str | None, str]:
    """Valida la descrizione del punto di ripristino contro metacaratteri shell/PowerShell."""
    desc = str(descrizione or "").strip()
    if not desc:
        return None, "Descrizione del punto di ripristino non valida: stringa vuota."
    if not _RESTORE_DESC_RE.fullmatch(desc):
        return (
            None,
            "Descrizione del punto di ripristino non valida (consentiti 3-80 caratteri alfanumerici, spazi e ._-():/).",
        )
    return desc, ""


def ha_punto_ripristino_recente(
    state_file: str | None = None,
    max_age_sec: int = _RESTORE_COOLDOWN_SEC,
) -> bool:
    """Verifica se PC Agent AI ha già creato un punto di ripristino entro le ultime `max_age_sec`."""
    stato = state_store.carica_json_file(state_file or GAMING_STATE_FILE)
    info = stato.get(_LAST_RESTORE_KEY)
    if not isinstance(info, dict):
        return False
    ts = info.get("timestamp")
    try:
        return (time.time() - float(ts)) < max_age_sec
    except (TypeError, ValueError):
        return False


def _classifica_errore_restore(dettaglio: str, usato_uac: bool) -> dict:
    if usato_uac and dettaglio == "annullato":
        return {
            "ok": False,
            "motivo": "annullato",
            "messaggio": "Creazione punto di ripristino annullata nella finestra UAC.",
        }
    low = (dettaglio or "").lower()
    cooldown_tokens = ("1440", "frequency", "disabled", "disabilit", "not enabled", "1058", "shadow")
    if any(tok in low for tok in cooldown_tokens):
        return {
            "ok": False,
            "motivo": "cooldown_o_disabilitato",
            "messaggio": (
                "Punto di ripristino non creato: Protezione sistema disabilitata su C: oppure "
                "è già stato creato un punto nelle ultime 24 ore (limite nativo Windows)."
            ),
        }
    return {
        "ok": False,
        "motivo": "errore",
        "messaggio": f"Impossibile creare il punto di ripristino: {dettaglio or 'errore sconosciuto'}.",
    }


def crea_punto_ripristino(
    descrizione: str = "PC Agent AI - Pre-Tuning",
    state_file: str | None = None,
    is_admin_fn: Callable[[], bool] | None = None,
    esegui_elevato_fn: Callable | None = None,
) -> dict:
    """Crea un Punto di Ripristino Windows (Checkpoint-Computer) in sicurezza con protezione -EncodedCommand."""
    desc, err = _valida_descrizione_restore(descrizione)
    if not desc:
        return {"ok": False, "motivo": "input_non_valido", "messaggio": err}

    ps_script = f"Checkpoint-Computer -Description '{desc}' -RestorePointType MODIFY_SETTINGS -ErrorAction Stop"
    b64 = base64.b64encode(ps_script.encode("utf-16-le")).decode("ascii")
    args = ["-NoProfile", "-NonInteractive", _PS_ENCODED_FLAG, b64]
    param_uac = f"-NoProfile -NonInteractive {_PS_ENCODED_FLAG} {b64}"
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
        return {"ok": False, "motivo": "errore", "messaggio": f"Errore creazione punto di ripristino: {exc}"}

    if ok:
        target = state_file or GAMING_STATE_FILE
        with state_store.transazione_json(target):
            stato = state_store.carica_json_file(target)
            stato[_LAST_RESTORE_KEY] = {"descrizione": desc, "timestamp": round(time.time(), 1)}
            state_store.salva_json_file(target, stato)
        tag = "1 UAC" if usato_uac else "Admin, zero UAC"
        return {
            "ok": True,
            "usato_uac": usato_uac,
            "descrizione": desc,
            "messaggio": f"Punto di ripristino '{desc}' creato/avviato correttamente ({tag}) ●.",
        }
    return _classifica_errore_restore(dettaglio, usato_uac)


def elenca_punti_ripristino(
    state_file: str | None = None,
    is_admin_fn: Callable[[], bool] | None = None,
) -> dict:
    """Elenca gli ultimi punti di ripristino di Windows (se Admin) e l'ultimo salvato da PC Agent AI."""
    stato = state_store.carica_json_file(state_file or GAMING_STATE_FILE)
    ultimo_locale = stato.get(_LAST_RESTORE_KEY)
    is_admin = is_admin_fn() if is_admin_fn is not None else state_store.e_amministratore()
    if not is_admin:
        return {
            "ok": True,
            "punti": [],
            "ultimo_locale": ultimo_locale,
            "richiede_admin": True,
            "messaggio": (
                "La lettura completa dei punti di ripristino di Windows richiede privilegi Admin."
                + (
                    f" Ultimo punto registrato localmente: '{ultimo_locale.get('descrizione')}'."
                    if isinstance(ultimo_locale, dict)
                    else ""
                )
            ),
        }

    ps_cmd = (
        "Get-ComputerRestorePoint | Select-Object SequenceNumber, Description, CreationTime, RestorePointType | "
        "Select-Object -Last 10 | ConvertTo-Json -Compress"
    )
    try:
        out = subprocess.check_output(
            ["powershell", "-NoProfile", "-Command", ps_cmd],
            encoding="utf-8",
            errors="ignore",
            stderr=subprocess.DEVNULL,
            timeout=10,
            creationflags=NO_WINDOW,
        ).strip()
        raw = json.loads(out) if out else []
        items = [raw] if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
        punti = [
            {
                "seq": item.get("SequenceNumber"),
                "descrizione": str(item.get("Description") or "").strip(),
                "creato_il": str(item.get("CreationTime") or "").strip(),
            }
            for item in items
            if isinstance(item, dict)
        ]
        msg = (
            f"Trovati {len(punti)} punti di ripristino Windows."
            if punti
            else "Nessun punto di ripristino Windows rilevato."
        )
        return {
            "ok": True,
            "punti": punti,
            "ultimo_locale": ultimo_locale,
            "richiede_admin": False,
            "messaggio": msg,
        }
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        return {
            "ok": False,
            "punti": [],
            "ultimo_locale": ultimo_locale,
            "richiede_admin": False,
            "messaggio": f"Impossibile leggere i punti di ripristino: {exc}",
        }


# ---------------------------------------------------------------------------
# Feature 5 (WinUtil-style Fixes): Ripristino integrità Windows & Stack Rete
# ---------------------------------------------------------------------------

_SYSTEM_FIX_ACTIONS: dict[str, tuple[str, list[str], str, int, str]] = {
    "check_health": (
        "dism.exe",
        ["/Online", "/Cleanup-Image", "/CheckHealth"],
        "/Online /Cleanup-Image /CheckHealth",
        120,
        "Verifica rapida immagine Windows (DISM /CheckHealth)",
    ),
    "scan_health": (
        "dism.exe",
        ["/Online", "/Cleanup-Image", "/ScanHealth"],
        "/Online /Cleanup-Image /ScanHealth",
        600,
        "Scansione integrità immagine Windows (DISM /ScanHealth)",
    ),
    "restore_health": (
        "dism.exe",
        ["/Online", "/Cleanup-Image", "/RestoreHealth"],
        "/Online /Cleanup-Image /RestoreHealth",
        600,
        "Riparazione immagine Windows (DISM /RestoreHealth)",
    ),
    "sfc": (
        "sfc.exe",
        ["/scannow"],
        "/scannow",
        600,
        "Verifica e riparazione file di sistema (sfc /scannow)",
    ),
    "winsock_reset": (
        _POWERSHELL_EXE,
        ["-NoProfile", "-Command", "netsh.exe winsock reset; ipconfig.exe /flushdns"],
        '-NoProfile -Command "netsh.exe winsock reset; ipconfig.exe /flushdns"',
        60,
        "Reset stack di rete Winsock + Flush DNS",
    ),
}


def esegui_fix_sistema(
    azione: str = "check_health",
    is_admin_fn: Callable[[], bool] | None = None,
    esegui_elevato_fn: Callable | None = None,
) -> dict:
    """Esegue un fix di sistema guidato e non distruttivo da allowlist fissa (DISM, SFC, Winsock)."""
    act = str(azione or "check_health").strip().lower()
    if act not in _SYSTEM_FIX_ACTIONS:
        validi = ", ".join(_SYSTEM_FIX_ACTIONS.keys())
        return {
            "ok": False,
            "azione": act,
            "messaggio": f"Azione fix non valida: '{azione}'. Azioni consentite: {validi}.",
        }

    exe, args, param_uac, timeout_sec, label = _SYSTEM_FIX_ACTIONS[act]
    try:
        if esegui_elevato_fn is not None:
            ok, usato_uac, dettaglio = esegui_elevato_fn(exe, args, param_uac, timeout=timeout_sec)
        else:
            ok, usato_uac, dettaglio = state_store.esegui_comando_elevato(
                exe, args, param_uac, timeout=timeout_sec, is_admin_fn=is_admin_fn
            )
    except OSError as exc:
        return {"ok": False, "azione": act, "messaggio": f"Errore durante {label}: {exc}"}

    if ok:
        tag = "1 UAC" if usato_uac else "Admin, zero UAC"
        extra = " Riavvia il PC per completare il reset di rete." if act == "winsock_reset" else ""
        det_str = f" {dettaglio}" if (not usato_uac and dettaglio) else ""
        return {
            "ok": True,
            "azione": act,
            "usato_uac": usato_uac,
            "messaggio": f"{label} completato/avviato ({tag}) ●.{extra}{det_str}",
        }
    if usato_uac and dettaglio == "annullato":
        return {"ok": False, "azione": act, "usato_uac": True, "messaggio": f"{label} annullato nella finestra UAC."}
    return {
        "ok": False,
        "azione": act,
        "usato_uac": usato_uac,
        "messaggio": f"Errore durante {label}: {dettaglio or 'comando fallito'}.",
    }


def leggi_build_windows() -> tuple[str, str]:
    """Legge (CurrentBuild, DisplayVersion) dal Registro Windows a zero subprocess."""
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion") as key:
            build = str(winreg.QueryValueEx(key, "CurrentBuild")[0] or "").strip()
            try:
                display_ver = str(winreg.QueryValueEx(key, "DisplayVersion")[0] or "").strip()
            except OSError:
                display_ver = ""
            return build, display_ver
    except OSError:
        return "", ""


def verifica_aggiornamento_windows_build(
    carica_cache_fn: Callable[[], dict] | None = None,
    salva_cache_fn: Callable[[dict], None] | None = None,
    leggi_build_fn: Callable[[], tuple[str, str]] | None = None,
    controlli_tweak: list[tuple[str, Callable[[], dict], str]] | None = None,
) -> dict:
    """Rileva un cambio di build Windows (es. 25H2 -> 26H2) e segnala eventuali tweak resettati."""
    build, display_ver = (leggi_build_fn or leggi_build_windows)()
    if not build:
        return {"aggiornato": False, "build": "", "display_version": "", "tweak_da_verificare": [], "messaggio": ""}

    if carica_cache_fn is None or salva_cache_fn is None:
        from modules import storage_tools
        from config.settings import HW_CACHE_FILE

        carica_cache = carica_cache_fn or (lambda: storage_tools.carica_hw_cache(default_path=HW_CACHE_FILE))
        salva_cache = salva_cache_fn or (lambda d: storage_tools.salva_hw_cache(d, default_path=HW_CACHE_FILE))
    else:
        carica_cache = carica_cache_fn
        salva_cache = salva_cache_fn

    cache = carica_cache()
    prev_build = str(cache.get("windows_build") or "").strip()
    prev_ver = str(cache.get("windows_display_version") or "").strip()

    if prev_build == build:
        return {
            "aggiornato": False,
            "build": build,
            "display_version": display_ver,
            "tweak_da_verificare": [],
            "messaggio": "",
        }

    salva_cache({"windows_build": build, "windows_display_version": display_ver})
    if not prev_build:
        return {
            "aggiornato": False,
            "build": build,
            "display_version": display_ver,
            "tweak_da_verificare": [],
            "messaggio": "",
        }

    da_verificare: list[str] = []
    if controlli_tweak is not None:
        for nome_tweak, fn_stato, chiave_ok in controlli_tweak:
            try:
                res = fn_stato()
                if isinstance(res, dict) and not res.get(chiave_ok, True):
                    da_verificare.append(nome_tweak)
            except Exception:
                pass

    da_label = f"{prev_ver} (Build {prev_build})" if prev_ver else f"Build {prev_build}"
    a_label = f"{display_ver} (Build {build})" if display_ver else f"Build {build}"
    if da_verificare:
        dettaglio = f"Tweak da verificare/ripristinare: {', '.join(da_verificare)}."
    else:
        dettaglio = "Tutti i tweak principali risultano ancora allineati."
    msg = f"Rilevato aggiornamento Windows ({da_label} -> {a_label}): {dettaglio}"
    return {
        "aggiornato": True,
        "build_precedente": prev_build,
        "build": build,
        "display_version": display_ver,
        "tweak_da_verificare": da_verificare,
        "messaggio": msg,
    }
