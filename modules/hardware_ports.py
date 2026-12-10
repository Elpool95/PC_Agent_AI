# Copyright (c) 2026 Elpool95
# SPDX-License-Identifier: MIT

"""Scanner della scheda madre e disabilitazione sicura/reversibile di porte e controller inutilizzati."""

import base64
import json
import os
import re
import subprocess

try:
    import winreg
except ImportError:  # pragma: no cover
    winreg = None

from config.settings import GAMING_STATE_FILE, NO_WINDOW
from modules import state_store

_ENUM_SUBKEY = r"SYSTEM\CurrentControlSet\Enum"
_CONFIGFLAG_DISABLED = 0x00000001
_INSTANCE_ID_RE = re.compile(r"^[A-Za-z0-9\\&_.\-{}\s]{4,220}$")
_FORBIDDEN_SHELL_CHARS = frozenset(";|\n\r$`'\"")

_SAFE_REG_TARGETS: tuple[tuple[str, str], ...] = (
    (r"ACPI\PNP0500", "Porta seriale COM"),
    (r"ACPI\PNP0501", "Porta seriale COM"),
    (r"ACPI\PNP0502", "Porta seriale COM"),
    (r"ACPI\PNP0400", "Porta parallela LPT"),
    (r"ACPI\PNP0401", "Porta parallela ECP"),
    (r"ACPI\PNP0700", "Controller Floppy legacy"),
    (r"ACPI\PNPB02F", "Game Port legacy"),
    (r"ROOT\KDNIC", "Kernel Debug NIC"),
    (r"ROOT\UNNAMED_DEVICE", "Audio virtuale"),
)

_LEGACY_ACPI_PREFIXES: tuple[tuple[str, str], ...] = (
    ("ACPI\\PNP0500\\", "Porta seriale COM"),
    ("ACPI\\PNP0501\\", "Porta seriale COM"),
    ("ACPI\\PNP0502\\", "Porta seriale COM"),
    ("ACPI\\PNP0400\\", "Porta parallela LPT"),
    ("ACPI\\PNP0401\\", "Porta parallela ECP"),
    ("ACPI\\PNP0700\\", "Controller Floppy legacy"),
    ("ACPI\\PNPB02F\\", "Game Port legacy"),
)


def _valida_instance_id(instance_id: str) -> str | None:
    """Valida strettamente un PnP InstanceId impedendo metacaratteri o injection."""
    if not isinstance(instance_id, str):
        return None
    cleaned = instance_id.strip()
    if not cleaned or any(ch in _FORBIDDEN_SHELL_CHARS for ch in cleaned):
        return None
    if not _INSTANCE_ID_RE.fullmatch(cleaned):
        return None
    return cleaned


def _pulisci_nome_reg(raw: str) -> str:
    """Rimuove eventuale prefisso risorse INF (@oemXX.inf,%chiave%;Nome) dai nomi del Registro."""
    txt = str(raw or "").strip()
    if txt.startswith("@") and ";" in txt:
        txt = txt.split(";", 1)[1].strip()
    return txt


def _leggi_voce_reg(key, nome_valore: str, default=None):
    try:
        val, _ = winreg.QueryValueEx(key, nome_valore)
        return val
    except OSError:
        return default


def _is_safe_reg_match(prefix: str, nome: str) -> bool:
    if prefix == r"ROOT\UNNAMED_DEVICE":
        low = nome.lower()
        return "nvidia virtual audio" in low or "nvvad" in low
    return True


def _scansiona_chiave_enum_reg(prefix: str, categoria: str) -> list[dict]:
    """Esplora le sottochiavi di HKLM\\SYSTEM\\CurrentControlSet\\Enum\\<prefix>."""
    if winreg is None:
        return []
    trovati: list[dict] = []
    sub_base = f"{_ENUM_SUBKEY}\\{prefix}"
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, sub_base, 0, winreg.KEY_READ) as parent:
            idx = 0
            while True:
                try:
                    sub_name = winreg.EnumKey(parent, idx)
                    idx += 1
                except OSError:
                    break
                with winreg.OpenKey(parent, sub_name, 0, winreg.KEY_READ) as dev_key:
                    raw_name = _leggi_voce_reg(dev_key, "FriendlyName") or _leggi_voce_reg(dev_key, "DeviceDesc") or sub_name
                    nome = _pulisci_nome_reg(raw_name) or prefix
                    if not _is_safe_reg_match(prefix, nome):
                        continue
                    cf = _leggi_voce_reg(dev_key, "ConfigFlags", 0)
                    flags_int = int(cf) if isinstance(cf, int) else 0
                    if (flags_int & _CONFIGFLAG_DISABLED) == 0:
                        trovati.append({
                            "instance_id": f"{prefix}\\{sub_name}",
                            "nome": nome,
                            "categoria": categoria,
                        })
    except OSError:
        pass
    return trovati


def _leggi_snapshot_porte(state_file: str | None = None) -> list[dict]:
    stato = state_store.carica_json_file(state_file or GAMING_STATE_FILE)
    raw = stato.get("ports_disabled_snapshot")
    if not isinstance(raw, list):
        return []
    puliti: list[dict] = []
    for item in raw:
        if isinstance(item, dict) and _valida_instance_id(item.get("instance_id", "")):
            puliti.append({
                "instance_id": item["instance_id"].strip(),
                "nome": str(item.get("nome") or item["instance_id"]).strip(),
                "categoria": str(item.get("categoria") or "Dispositivo PnP").strip(),
            })
    return puliti


def stato_porte_inutilizzate_rapido(state_file: str | None = None) -> dict:
    """Rileva in <2ms via Registro Windows (zero subprocess) se restano porte/controller sicuri attivi."""
    sicuri_attivi: list[dict] = []
    if os.name == "nt":
        for prefix, categoria in _SAFE_REG_TARGETS:
            sicuri_attivi.extend(_scansiona_chiave_enum_reg(prefix, categoria))
    gestiti = _leggi_snapshot_porte(state_file=state_file)
    return {
        "sicuri_attivi": sicuri_attivi,
        "disabilitati_gestiti": gestiti,
        "totale_attivi": len(sicuri_attivi),
        "totale_gestiti": len(gestiti),
        "attivo": len(sicuri_attivi) == 0,
    }


def _classifica_target_sicuro(iid_up: str, nome: str) -> str | None:
    if any(iid_up.startswith(p) for p in ("USB\\", "FTDIBUS\\", "BTHENUM\\", "PCI\\")):
        return None
    for prefix, categoria in _LEGACY_ACPI_PREFIXES:
        if iid_up.startswith(prefix):
            return categoria
    if iid_up.startswith("ROOT\\KDNIC\\"):
        return "Kernel Debug NIC"
    if iid_up.startswith("ROOT\\UNNAMED_DEVICE\\"):
        low = nome.lower()
        if "nvidia virtual audio" in low or "nvvad" in low:
            return "Audio virtuale NVIDIA"
    return None


def _e_audio_display_gpu(iid_up: str) -> bool:
    """Identifica i controller audio HDMI/DisplayPort integrati in GPU NVIDIA, AMD o Intel."""
    if iid_up.startswith("HDAUDIO\\FUNC_01&VEN_10DE") or iid_up.startswith("HDAUDIO\\FUNC_01&VEN_1002"):
        return True
    return iid_up.startswith("HDAUDIO\\FUNC_01&VEN_8086&DEV_28") or iid_up.startswith("INTELAUDIO\\FUNC_01&VEN_8086&DEV_28")


def _ha_altro_audio_ok(devices: list[dict]) -> bool:
    for dev in devices:
        if str(dev.get("Class") or "").upper() != "MEDIA":
            continue
        if str(dev.get("Status") or "").upper() != "OK":
            continue
        iid_up = str(dev.get("InstanceId") or "").strip().upper()
        if iid_up.startswith("ROOT\\UNNAMED_DEVICE\\") or _e_audio_display_gpu(iid_up):
            continue
        return True
    return False


def _classifica_target_opzionale(iid_up: str, altro_audio_ok: bool) -> str | None:
    if altro_audio_ok and _e_audio_display_gpu(iid_up):
        return "Audio HDMI/DP GPU"
    if iid_up.startswith("SWD\\MSRRAS\\MS_"):
        return "WAN Miniport VPN/PPPoE"
    return None


def _costruisci_consigli_bios(
    pcie_empty: list[dict],
    sata_disks: list[dict],
    sata_controllers: list[dict] | None = None,
) -> list[str]:
    consigli: list[str] = []
    for rp in pcie_empty:
        nome = str(rp.get("FriendlyName") or "PCI Express Root Port").strip()
        iid = str(rp.get("InstanceId") or "").strip()
        if iid:
            consigli.append(f"{nome} ({iid}): nessun dispositivo collegato — disabilitabile da BIOS.")
    sata_count = sum(
        1
        for d in sata_disks
        if "NVME" not in str(d.get("PNPDeviceID") or "").upper()
        and "USB" not in str(d.get("InterfaceType") or "").upper()
    )
    ctrl_list = sata_controllers or []
    if ctrl_list and sata_count == 0:
        consigli.append("Controller SATA AHCI attivo con 0 dischi SATA collegati — disabilitabile completamente da BIOS.")
    elif sata_count > 0:
        n_ctrl = len(ctrl_list) or 1
        consigli.append(
            f"Controller SATA AHCI ({n_ctrl}): {sata_count} dischi SATA collegati — eventuali porte SATA vuote possono essere spente da BIOS (Storage Configuration)."
        )
    return consigli


def _classifica_dispositivi_pnp(
    devices: list[dict],
    pcie_empty: list[dict],
    sata_disks: list[dict],
    snapshot: list[dict],
    sata_controllers: list[dict] | None = None,
) -> dict:
    sicuri_attivi: list[dict] = []
    opzionali_attivi: list[dict] = []
    anomalie: list[dict] = []
    snap_ids = {item["instance_id"].upper() for item in snapshot}
    disabilitati_mappa: dict[str, dict] = {item["instance_id"].upper(): dict(item) for item in snapshot}
    altro_audio_ok = _ha_altro_audio_ok(devices)

    for dev in devices:
        iid = _valida_instance_id(str(dev.get("InstanceId") or ""))
        if not iid:
            continue
        iid_up = iid.upper()
        status = str(dev.get("Status") or "").strip()
        problem = str(dev.get("Problem") or "").strip()
        nome = _pulisci_nome_reg(str(dev.get("FriendlyName") or iid))

        if problem in ("CM_PROB_FAILED_INSTALL", "28"):
            anomalie.append({
                "instance_id": iid,
                "nome": nome,
                "problema": "CM_PROB_FAILED_INSTALL" if problem == "28" else problem,
                "nota": "Driver mancante (non disabilitare: installare i driver ufficiali del chipset/produttore scheda madre).",
            })
            continue

        cat_sicura = _classifica_target_sicuro(iid_up, nome)
        cat_opz = _classifica_target_opzionale(iid_up, altro_audio_ok)
        if status.upper() == "OK":
            if cat_sicura:
                sicuri_attivi.append({"instance_id": iid, "nome": nome, "categoria": cat_sicura})
            elif cat_opz:
                opzionali_attivi.append({"instance_id": iid, "nome": nome, "categoria": cat_opz})
        elif iid_up in snap_ids or (cat_sicura and status.upper() == "ERROR"):
            disabilitati_mappa.setdefault(
                iid_up,
                {"instance_id": iid, "nome": nome, "categoria": cat_sicura or cat_opz or "Dispositivo PnP"},
            )

    return {
        "sicuri_attivi": sicuri_attivi,
        "opzionali_attivi": opzionali_attivi,
        "disabilitati_gestiti": list(disabilitati_mappa.values()),
        "consigli_bios": _costruisci_consigli_bios(pcie_empty, sata_disks, sata_controllers=sata_controllers),
        "anomalie": anomalie,
    }


def _formatta_report_porte(board: dict, classificati: dict) -> str:
    prod = str(board.get("Manufacturer") or "").strip()
    modello = str(board.get("Product") or "").strip()
    bios = str(board.get("BIOS") or "").strip()
    header_mb = " ".join(p for p in (prod, modello) if p) or "Scheda madre Windows"
    if bios:
        header_mb += f" (BIOS {bios})"

    righe = [f"Scansione porte & controller — {header_mb}:"]
    sicuri = classificati["sicuri_attivi"]
    opzionali = classificati["opzionali_attivi"]
    gestiti = classificati["disabilitati_gestiti"]

    if sicuri:
        righe.append(f"  • Disabilitabili in sicurezza da Windows ({len(sicuri)}):")
        for d in sicuri:
            righe.append(f"    - {d['nome']} [{d['categoria']}] ({d['instance_id']})")
    else:
        righe.append("  • Nessuna porta/controller sicuro inutilizzato attivo (ottimizzato ●).")

    if opzionali:
        righe.append(f"  • Disabilitabili opzionali ({len(opzionali)} — solo se non usati):")
        for d in opzionali:
            righe.append(f"    - {d['nome']} [{d['categoria']}] ({d['instance_id']})")

    if gestiti:
        righe.append(f"  • Attualmente disabilitati con ripristino 1-click ({len(gestiti)}):")
        for d in gestiti:
            righe.append(f"    - {d['nome']} ({d['instance_id']})")

    if classificati["consigli_bios"]:
        righe.append("  • Porte fisiche vuote (solo BIOS):")
        for c in classificati["consigli_bios"]:
            righe.append(f"    - {c}")

    if classificati["anomalie"]:
        righe.append("  • Anomalie driver rilevate (NON disabilitare):")
        for a in classificati["anomalie"]:
            righe.append(f"    - {a['nome']} ({a['instance_id']}): {a['nota']}")

    return "\n".join(righe)


_PS_SCAN_SCRIPT = (
    "$b = Get-CimInstance Win32_BaseBoard -ErrorAction SilentlyContinue | Select-Object -First 1 Manufacturer, Product;"
    "$bi = Get-CimInstance Win32_BIOS -ErrorAction SilentlyContinue | Select-Object -First 1 SMBIOSBIOSVersion;"
    "$devs = @(Get-PnpDevice -ErrorAction SilentlyContinue | "
    "Where-Object { ($_.Present -and $_.Class -in @('Ports','Net','MEDIA','System')) -or ([string]$_.Problem) -in @('CM_PROB_FAILED_INSTALL','28') } | "
    "Select-Object @{N='Class';E={[string]$_.Class}}, @{N='Status';E={[string]$_.Status}}, "
    "@{N='Problem';E={[string]$_.Problem}}, FriendlyName, InstanceId);"
    "$pcie = @(); $sata_ctrl = @();"
    "Get-PnpDevice -PresentOnly -ErrorAction SilentlyContinue | Where-Object { $_.InstanceId -like 'PCI\\*' } | "
    "ForEach-Object { "
    "$cid = @((Get-PnpDeviceProperty -InstanceId $_.InstanceId -KeyName 'DEVPKEY_Device_CompatibleIds' -ErrorAction SilentlyContinue).Data); "
    "if ($cid -contains 'PCI\\CC_0604') { "
    "$ch = (Get-PnpDeviceProperty -InstanceId $_.InstanceId -KeyName 'DEVPKEY_Device_Children' -ErrorAction SilentlyContinue).Data; "
    "if (-not $ch -or $ch.Count -eq 0) { $pcie += [pscustomobject]@{FriendlyName=$_.FriendlyName; InstanceId=$_.InstanceId} } "
    "} elseif ($cid -contains 'PCI\\CC_0106' -and [string]$_.Status -eq 'OK') { "
    "$sata_ctrl += [pscustomobject]@{FriendlyName=$_.FriendlyName; InstanceId=$_.InstanceId} "
    "} };"
    "$sata = @(Get-CimInstance Win32_DiskDrive -ErrorAction SilentlyContinue | Select-Object Model, PNPDeviceID, InterfaceType);"
    "@{board=@{Manufacturer=$b.Manufacturer; Product=$b.Product; BIOS=$bi.SMBIOSBIOSVersion}; "
    "devices=$devs; pcie_empty=$pcie; sata_controllers=$sata_ctrl; sata_disks=$sata} | ConvertTo-Json -Depth 4 -Compress"
)


def _as_list(val) -> list:
    if isinstance(val, list):
        return val
    if isinstance(val, dict):
        return [val]
    return []


def scansiona_porte_inutilizzate(state_file: str | None = None) -> dict:
    """Esegue la scansione PnP/scheda madre individuando porte sicure, opzionali, BIOS e anomalie driver."""
    snapshot = _leggi_snapshot_porte(state_file=state_file)
    if os.name != "nt":
        classificati = _classifica_dispositivi_pnp([], [], [], snapshot)
        return {
            "ok": True,
            "board": {},
            **classificati,
            "testo": _formatta_report_porte({}, classificati),
        }

    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-Command", _PS_SCAN_SCRIPT],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="ignore",
            timeout=12,
            creationflags=NO_WINDOW,
        )
        if res.returncode != 0 or not (res.stdout or "").strip():
            raise RuntimeError((res.stderr or "scansione PnP fallita").strip())
        payload = json.loads(res.stdout.strip())
    except Exception as exc:
        rapido = stato_porte_inutilizzate_rapido(state_file=state_file)
        return {
            "ok": False,
            "errore": str(exc),
            "board": {},
            "sicuri_attivi": rapido["sicuri_attivi"],
            "opzionali_attivi": [],
            "disabilitati_gestiti": rapido["disabilitati_gestiti"],
            "consigli_bios": [],
            "anomalie": [],
            "testo": f"Scansione estesa scheda madre non riuscita ({exc}). Target rilevati da Registro: {rapido['totale_attivi']}.",
        }

    board = payload.get("board") if isinstance(payload.get("board"), dict) else {}
    classificati = _classifica_dispositivi_pnp(
        _as_list(payload.get("devices")),
        _as_list(payload.get("pcie_empty")),
        _as_list(payload.get("sata_disks")),
        snapshot,
        sata_controllers=_as_list(payload.get("sata_controllers")),
    )
    return {
        "ok": True,
        "board": board,
        **classificati,
        "testo": _formatta_report_porte(board, classificati),
    }


def _ps_quote(val: str) -> str:
    return "'" + val.replace("'", "''") + "'"


def _esegui_pnputil_batch(
    azione: str,
    instance_ids: list[str],
    exec_elevated_fn=None,
) -> tuple[bool, bool, str]:
    if azione not in ("/disable-device", "/enable-device") or not instance_ids:
        return False, False, "azione o elenco dispositivi non valido"

    if callable(exec_elevated_fn):
        if len(instance_ids) == 1:
            return exec_elevated_fn("pnputil.exe", [azione, instance_ids[0]], f'pnputil.exe {azione} "{instance_ids[0]}"')
        ps_lines = [f"& pnputil.exe {azione} {_ps_quote(iid)}" for iid in instance_ids]
        encoded = base64.b64encode("; ".join(ps_lines).encode("utf-16-le")).decode("ascii")
        args = ["-NoProfile", "-ExecutionPolicy", "Bypass", "-EncodedCommand", encoded]
        return exec_elevated_fn("powershell.exe", args, " ".join(args))

    if state_store.e_amministratore():
        errori: list[str] = []
        for iid in instance_ids:
            res = subprocess.run(
                ["pnputil.exe", azione, iid],
                capture_output=True,
                text=True,
                encoding="cp850",
                errors="ignore",
                timeout=15,
                creationflags=NO_WINDOW,
            )
            if res.returncode != 0:
                err = (res.stderr or res.stdout or f"codice {res.returncode}").strip()
                errori.append(f"{iid}: {err}")
        if errori:
            return False, False, "; ".join(errori[:3])
        return True, False, ""

    ps_lines = [f"& pnputil.exe {azione} {_ps_quote(iid)}" for iid in instance_ids]
    encoded = base64.b64encode("; ".join(ps_lines).encode("utf-16-le")).decode("ascii")
    args = ["-NoProfile", "-ExecutionPolicy", "Bypass", "-EncodedCommand", encoded]
    return state_store.esegui_comando_elevato("powershell.exe", args, " ".join(args))


def _filtra_target_disabilitazione(
    scan: dict,
    instance_ids: list[str] | None,
    includi_opzionali: bool,
) -> tuple[list[dict], list[str]]:
    sicuri_map = {d["instance_id"].upper(): d for d in scan.get("sicuri_attivi", []) if _valida_instance_id(d.get("instance_id", ""))}
    opz_map = {d["instance_id"].upper(): d for d in scan.get("opzionali_attivi", []) if _valida_instance_id(d.get("instance_id", ""))}
    consentiti = dict(sicuri_map)
    if includi_opzionali or instance_ids is not None:
        consentiti.update(opz_map)

    if instance_ids is None:
        pool = list(sicuri_map.values())
        if includi_opzionali:
            pool.extend(opz_map.values())
        return pool, []

    selezionati: list[dict] = []
    rifiutati: list[str] = []
    visti: set[str] = set()
    for raw_id in instance_ids:
        iid = _valida_instance_id(raw_id)
        if not iid:
            rifiutati.append(str(raw_id))
            continue
        up = iid.upper()
        if up not in consentiti:
            rifiutati.append(iid)
            continue
        if up not in visti:
            visti.add(up)
            selezionati.append(consentiti[up])
    return selezionati, rifiutati


def disabilita_porte_inutilizzate(
    instance_ids: list[str] | None = None,
    includi_opzionali: bool = False,
    state_file: str | None = None,
    scan_fn=None,
    exec_elevated_fn=None,
    invalidate_cache_fn=None,
) -> str:
    """Disabilita in modo reversibile le porte/controller inutilizzati in allowlist (0 UAC se Admin, 1 UAC altrimenti)."""
    scan = scan_fn() if callable(scan_fn) else scansiona_porte_inutilizzate(state_file=state_file)
    target_list, rifiutati = _filtra_target_disabilitazione(scan, instance_ids, includi_opzionali)
    if rifiutati and not target_list:
        return f"Nessun dispositivo disabilitato: ID non in allowlist sicura o non valido ({', '.join(rifiutati[:3])})."
    if not target_list:
        return "Nessuna porta o controller inutilizzato attivo da disabilitare ●."

    ids = [d["instance_id"] for d in target_list]
    try:
        ok, usato_uac, dettaglio = _esegui_pnputil_batch("/disable-device", ids, exec_elevated_fn=exec_elevated_fn)
        if not ok:
            if usato_uac:
                return "Disabilitazione porte HW annullata dall'utente nella finestra UAC."
            return f"Errore durante la disabilitazione delle porte HW: {dettaglio or 'pnputil fallito'}"

        path_stato = state_file or GAMING_STATE_FILE
        with state_store.transazione_json(path_stato):
            stato = state_store.carica_json_file(path_stato)
            correnti = {item["instance_id"].upper(): item for item in _leggi_snapshot_porte(path_stato)}
            for d in target_list:
                correnti[d["instance_id"].upper()] = d
            stato["ports_disabled_snapshot"] = list(correnti.values())
            state_store.salva_json_file(path_stato, stato)

        if callable(invalidate_cache_fn):
            invalidate_cache_fn()
        nomi = ", ".join(d["nome"] for d in target_list)
        tag = "1 UAC" if usato_uac else "Admin, zero UAC"
        nota_rif = f" (ignorati fuori allowlist: {len(rifiutati)})" if rifiutati else ""
        return f"Disabilitate {len(target_list)} porte/controller inutilizzati ({tag}): {nomi}{nota_rif} ●."
    except Exception as exc:
        return f"Errore durante la disabilitazione delle porte HW: {exc}"


def ripristina_porte_inutilizzate(
    state_file: str | None = None,
    exec_elevated_fn=None,
    invalidate_cache_fn=None,
) -> str:
    """Riabilita tutte le porte/controller precedentemente disabilitati tramite lo snapshot persistente."""
    path_stato = state_file or GAMING_STATE_FILE
    snapshot = _leggi_snapshot_porte(state_file=path_stato)
    if not snapshot:
        return "Nessuna porta/controller precedentemente disabilitato da ripristinare."

    ids = [d["instance_id"] for d in snapshot]
    try:
        ok, usato_uac, dettaglio = _esegui_pnputil_batch("/enable-device", ids, exec_elevated_fn=exec_elevated_fn)
        if not ok:
            if usato_uac:
                return "Ripristino porte HW annullato nella finestra UAC."
            return f"Errore durante il ripristino delle porte HW: {dettaglio or 'pnputil fallito'}"

        with state_store.transazione_json(path_stato):
            stato = state_store.carica_json_file(path_stato)
            stato.pop("ports_disabled_snapshot", None)
            state_store.salva_json_file(path_stato, stato)

        if callable(invalidate_cache_fn):
            invalidate_cache_fn()
        tag = "1 UAC" if usato_uac else "Admin, zero UAC"
        return f"Ripristinate {len(ids)} porte/controller hardware ({tag}) ○."
    except Exception as exc:
        return f"Errore durante il ripristino delle porte HW: {exc}"
