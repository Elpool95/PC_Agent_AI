# Copyright (c) 2026 Elpool95
# SPDX-License-Identifier: MIT
"""Azioni locali della GUI (Top Process, Storage + hiberfil.sys, RAM Detail, GPU DDU, Winget) estratte da agent_win11.py."""

import os
import psutil

from config import settings as config
from modules import ascii_ui, tools


def azione_stato_locale(gui) -> None:
    """Mostra Top Process CPU/RAM e aggregato per applicazione nella console GUI."""
    sys_info = tools.analizza_sistema(limite=10)
    righe = [
        f"Stato istantaneo — CPU: {sys_info.get('cpu_percent', 0)}% | "
        f"RAM: {sys_info.get('ram_usata_gb', 0)}/{sys_info.get('ram_totale_gb', 0)} GB ({sys_info.get('ram_percent', 0)}%)",
        f"Top {len(sys_info['top_processi_cpu'])} processi CPU (con processo padre):",
    ]
    for p in sys_info["top_processi_cpu"]:
        padre = f"  ← {p['parent']}" if p.get("parent") else ""
        ram_s = f" | {p['ram_mb']} MB" if "ram_mb" in p else ""
        righe.append(f"  - {p['name']} (PID {p['pid']}): {p['cpu_percent']}%{ram_s}{padre}")

    righe.append(f"Top {len(sys_info['top_processi_ram'])} processi RAM (con processo padre):")
    for p in sys_info["top_processi_ram"]:
        padre = f"  ← {p['parent']}" if p.get("parent") else ""
        cpu_s = f" | CPU {p['cpu_percent']}%" if "cpu_percent" in p else ""
        righe.append(f"  - {p['name']} (PID {p['pid']}): {p['ram_mb']} MB{cpu_s}{padre}")

    if sys_info.get("top_app_ram"):
        righe.append("Totale aggregato per applicazione (Top 5 RAM):")
        for a in sys_info["top_app_ram"]:
            righe.append(f"  - {a['name']} ({a['istanze']} proc.): {a['ram_mb']} MB | CPU {a['cpu_percent']}%")

    righe.append("")
    gui.root.after(0, gui.aggiungi_testo, "Sistema", "\n".join(righe))


def _formatta_righe_dischi(dischi: list, salute_map: dict) -> list[str]:
    righe = ["Stato partizioni, salute S.M.A.R.T. e temperature:"]
    for d in dischi:
        lettera = str(d["unita"])[0].upper() if d.get("unita") else ""
        s = salute_map.get(lettera, {})
        avviso = "  [SPAZIO CRITICO]" if d["percent"] >= config.DISK_CRIT else ""
        mod_str = f" [{s['modello']} | {s['tipo']} {s['bus']}]" if s.get("modello") else ""
        righe.append(
            f"  - {d['unita']}{mod_str}  Usati: {d['usati_gb']}/{d['totali_gb']} GB ({d['percent']}%) | Liberi: {d['liberi_gb']} GB{avviso}"
        )
        if s:
            dettagli = [f"Salute: {s.get('etichetta', 'N/D')}", f"Temp: {s.get('temperatura_c', 'N/D')}"]
            if s.get("power_on_hours") is not None:
                dettagli.append(f"Ore: {s['power_on_hours']} h")
            if s.get("data_written_gb") is not None:
                gb_w = s["data_written_gb"]
                dettagli.append(f"Scritture: {gb_w / 1024:.1f} TB" if gb_w >= 1024 else f"Scritture: {gb_w:.0f} GB")
            righe.append("    " + " | ".join(dettagli))
    return righe


def chiedi_pulizia_storage_avanzato(gui, storage_adv: dict) -> None:
    """Propone in opt-in la pulizia delle cache avanzate (Windows Update, Delivery, dev cache)."""
    tot_adv = float(storage_adv.get("totale_mb", 0) or 0)
    voci = [c["nome"] for c in storage_adv.get("cartelle", []) if c.get("mb", 0) > 0]
    if tot_adv < 100 or not voci:
        return
    if gui._chiedi_conferma_utente(
        f"Rilevate cache avanzate opt-in per ~{tot_adv:.1f} MB ({', '.join(voci)}).\n\n"
        "Vuoi svuotare ora queste cache (azione facoltativa)?"
    ):
        res_adv = tools.pulisci_storage_avanzato()
        gui.root.after(0, gui.aggiungi_testo, "Sistema", f"{res_adv['messaggio']}\n")


def azione_dischi_locale(gui) -> None:
    """Report Storage completo (S.M.A.R.T., cache, storage avanzato, hiberfil.sys) e pulizie guidate."""
    dischi = tools.monitora_archiviazione()
    salute_map = tools.stato_salute_dischi(gui.dischi_info_hw or None)
    righe = _formatta_righe_dischi(dischi, salute_map)

    cache_c = tools.analizza_cache_pulibili_c()
    if getattr(tools.analizza_spazio_disco, "__module__", "") == "modules.tools":
        pre_mb = {c["percorso"]: c["mb"] for c in cache_c.get("cartelle", []) if "percorso" in c and "mb" in c}
        analisi_c = tools.analizza_spazio_disco("C:", cache_mb=pre_mb)
    else:
        analisi_c = tools.analizza_spazio_disco("C:")

    if analisi_c["cartelle_analizzate"]:
        righe.append("Principali cartelle/cache su C::")
        for c in analisi_c["cartelle_analizzate"]:
            righe.append(f"  - {c['cartella']}: {c['mb']} MB ({c['percorso']})")
    if cache_c.get("cartelle"):
        righe.append(f"Cache pulibili in sicurezza su C: (totale ~{cache_c['totale_mb']} MB):")
        for item in cache_c["cartelle"]:
            if item["mb"] > 0:
                righe.append(f"  - {item['nome']}: {item['mb']} MB ({item['percorso']})")

    storage_adv = tools.analizza_storage_avanzato()
    voci_adv = [c for c in storage_adv.get("cartelle", []) if c.get("mb", 0) > 0]
    if voci_adv:
        righe.append(
            f"Cache avanzate opt-in (totale ~{storage_adv.get('totale_mb', 0)} MB; WinSxS pulibile via Agent AI):"
        )
        for item in voci_adv:
            righe.append(f"  - {item['nome']}: {item['mb']} MB ({item['percorso']})")

    hiber = tools.stato_ibernazione() if hasattr(tools, "stato_ibernazione") else {}
    hiber_gb = float(hiber.get("hiberfil_gb") or 0.0)
    if hiber.get("abilitata") or hiber.get("hiberfil_presente"):
        righe.append(f"Ibernazione Windows (C:\\hiberfil.sys): ATTIVA (~{hiber_gb:.2f} GB occupati su C:)")
    else:
        righe.append("Ibernazione Windows: disattivata (0 GB occupati da hiberfil.sys) ●")

    consigli_opt = []
    for d in dischi:
        lettera = str(d["unita"])[0].upper() if d.get("unita") else ""
        s = salute_map.get(lettera, {})
        tipo_d = str(s.get("tipo") or "").upper()
        bus_d = str(s.get("bus") or "").upper()
        if not lettera:
            continue
        if tipo_d == "SSD" or bus_d == "NVME":
            consigli_opt.append(f"{lettera}: TRIM (SSD)")
        elif tipo_d == "HDD":
            consigli_opt.append(f"{lettera}: Deframmentazione (HDD)")
    if consigli_opt:
        righe.append(
            "Ottimizzazione dischi consigliata (chiedi all'Agent es. 'deframmenta D:' o 'ottimizza tutti i dischi'):"
        )
        righe.append("  - " + " | ".join(consigli_opt))
    righe.append("")
    gui.root.after(0, gui.aggiungi_testo, "Sistema", "\n".join(righe))

    c_pct = next((d["percent"] for d in dischi if str(d.get("unita", "")).upper().startswith("C")), 0)
    if cache_c.get("totale_mb", 0) >= 50 or (c_pct >= config.DISK_WARN and cache_c.get("totale_mb", 0) >= 10):
        if gui._chiedi_conferma_utente(
            f"Rilevate cache pulibili in sicurezza su C: per ~{cache_c['totale_mb']} MB "
            "(DirectX Shader Cache, NVIDIA DX/GLCache, Temp).\n\n"
            "Vuoi eseguire ora la pulizia mirata (elimina solo file non in uso)?"
        ):
            res_clean = tools.pulisci_cache_mirata_c()
            gui.root.after(0, gui.aggiungi_testo, "Sistema", f"{res_clean['messaggio']}\n")

    chiedi_pulizia_storage_avanzato(gui, storage_adv)

    if hiber.get("abilitata") and hiber_gb >= 0.5 and hasattr(tools, "imposta_ibernazione"):
        if gui._chiedi_conferma_utente(
            "Ibernazione Windows (hiberfil.sys)",
            f"L'ibernazione di Windows sta occupando ~{hiber_gb:.2f} GB in C:\\hiberfil.sys.\n\n"
            "Vuoi disattivarla per liberare subito questo spazio su SSD (reversibile con 'powercfg /h on')?",
        ):
            res_hib = tools.imposta_ibernazione(False)
            gui.root.after(0, gui.aggiungi_testo, "Sistema", f"{res_hib}\n")


def azione_ram_locale(gui) -> None:
    """Mostra dettaglio RAM, profilo XMP/EXPO, BIOS/Scheda Madre ed errori Gestione Dispositivi."""
    ram_hw = tools.info_banchi_ram()
    ram = psutil.virtual_memory()
    try:
        swap = psutil.swap_memory()
        swap_str = f"{round(swap.used / (1024**3), 2)} / {round(swap.total / (1024**3), 2)} GB ({swap.percent}%)"
    except Exception:
        swap_str = "N/D (Performance Counters disabilitati)"
    xmp_eval = tools.valuta_profilo_xmp_ram(ram_hw)
    bios = tools.leggi_info_bios()
    dev_errs = tools.scansiona_errori_gestione_dispositivi()
    righe = [
        f"Configurazione RAM: {ram_hw['totale_gb']} GB {ram_hw['tipo']} @ {ram_hw['frequenza_mhz']} MHz ({ram_hw['modalita_canale']})",
        f"Profilo RAM / XMP: {xmp_eval['messaggio']}",
        f"Utilizzo attuale: {round(ram.used / (1024**3), 2)} / {round(ram.total / (1024**3), 2)} GB ({ram.percent}%) | Disponibile: {round(ram.available / (1024**3), 2)} GB",
        f"Memoria virtuale (Paging): {swap_str}",
        f"Scheda Madre / BIOS: {bios.get('scheda_madre', 'N/D')} | {bios.get('produttore', 'N/D')} {bios.get('versione', 'N/D')} ({bios.get('data_rilascio', 'N/D')})",
        "Dettaglio banchi fisici:",
    ]
    for b in ram_hw["banchi"]:
        righe.append(
            f"  - {b['slot']} ({b['bank']}): {b['gb']} GB {b['tipo']} @ {b['frequenza_mhz']} MHz | {b['voltaggio']} | Modello: {b['part_number'] or 'N/D'}"
        )
    if dev_errs:
        righe.append(f"Gestione Dispositivi ({len(dev_errs)} errori rilevati):")
        for err in dev_errs:
            righe.append(f"  - {err['nome']} [Codice {err['codice_errore']}]: {err['descrizione_errore']}")
    else:
        righe.append("Gestione Dispositivi: nessun errore hardware/driver rilevato ●.")
    righe.append("")
    gui.root.after(0, gui.aggiungi_testo, "Sistema", "\n".join(righe))


def mostra_dashboard_ascii(gui) -> None:
    """Renderizza nella console il ritratto ASCII code-particle con barre telemetriche live."""
    cpu_pct = psutil.cpu_percent(interval=None)
    ram_pct = psutil.virtual_memory().percent
    try:
        disk_pct = psutil.disk_usage(os.environ.get("SystemDrive", "C:") + "\\").percent
    except OSError:
        disk_pct = 0.0
    righe = [
        ("┌──────────────────────────────────────────┐", "ascii_cyan"),
        ("│  PC AGENT AI // ASCII TELEMETRY SNAPSHOT │", "ascii_white"),
        ("├──────────────────────────────────────────┤", "ascii_cyan"),
        (f"│  CPU  {ascii_ui.formatta_barra_ascii(cpu_pct):<34} │", "ascii_cyan"),
        (f"│  RAM  {ascii_ui.formatta_barra_ascii(ram_pct):<34} │", "ascii_amber"),
        (f"│  DISK {ascii_ui.formatta_barra_ascii(disk_pct):<34} │", "ascii_green"),
        ("│  MODI: Gaming · Balance · DDU · Events   │", "ascii_gold"),
        ("└──────────────────────────────────────────┘", "ascii_cyan"),
    ]
    ascii_ui.renderizza_banner_ascii(gui.chat_area, info_righe=righe)


def azione_gpu_ddu_locale(gui) -> None:
    """Scansiona Driver Store GPU / cache shader / blocco Windows Update e avvia la pulizia DDU nativa."""
    scan = tools.scansiona_driver_gpu_store()
    riepilogo = scan.get("riepilogo") or "Scansione driver GPU completata."
    gui.root.after(0, gui.aggiungi_testo, "Sistema", f"{riepilogo}\n")

    vecchi = scan.get("pacchetti_vecchi") or []
    cache_mb = (scan.get("cache_shader") or {}).get("totale_mb", 0.0)
    wu_attivo = bool((scan.get("blocco_wu") or {}).get("attivo", False))

    if not vecchi and cache_mb <= 0 and wu_attivo:
        gui.root.after(
            0,
            gui.aggiungi_testo,
            "Sistema",
            "Driver Store GPU già pulito e blocco Windows Update attivo ●.\n",
        )
        return

    nomi_vecchi = ", ".join(v.get("published_name", "") for v in vecchi[:8])
    if len(vecchi) > 8:
        nomi_vecchi += f" (+{len(vecchi) - 8})"
    prompt = (
        "Pulizia DDU nativa GPU:\n\n"
        f"- Pacchetti driver GPU vecchi/inutilizzati: {len(vecchi)}"
        + (f" ({nomi_vecchi})" if nomi_vecchi else "")
        + f"\n- Cache shader GPU da pulire: {cache_mb} MB"
        + (
            "\n- Blocco driver Windows Update: verrà ATTIVATO (impedisce sovrascritture future)"
            if not wu_attivo
            else "\n- Blocco driver Windows Update: già attivo"
        )
        + "\n\nIl driver GPU attualmente in uso NON verrà toccato.\nProcedere con la pulizia?"
    )
    if not gui._chiedi_conferma_utente("GPU DDU — Pulizia driver vecchi", prompt):
        gui.root.after(0, gui.aggiungi_testo, "Sistema", "Pulizia GPU DDU annullata dall'utente.\n")
        return

    res = tools.pulisci_driver_vecchi_gpu(modalita="solo_vecchi", includi_cache_shader=True, blocca_wu=True)
    gui.root.after(0, gui.aggiungi_testo, "Sistema", f"{res.get('messaggio', 'Pulizia completata.')}\n")


def azione_winget_locale(gui) -> None:
    """Verifica aggiornamenti app/runtime e bloatware UWP tramite Winget senza richiedere AI."""
    if not tools.winget_disponibile():
        gui.root.after(0, gui.aggiungi_testo, "Sistema", "Microsoft Winget non disponibile su questo PC.\n")
        return

    up_info = tools.elenca_aggiornamenti_winget()
    bloat = tools.elenca_bloatware_installato()
    agg = up_info.get("aggiornamenti") or []
    cve_total = up_info.get("cve_total", 0)
    pkg_cve = up_info.get("pacchetti_con_cve", 0)

    righe = [
        f"Winget Check — Aggiornamenti disponibili: {up_info.get('totale', len(agg))} "
        f"(di cui {up_info.get('runtime_gaming', 0)} runtime gaming/sistema, "
        f"{pkg_cve} con CVE note / {cve_total} CVE totali):"
    ]
    for p in agg[:15]:
        tag = " [RUNTIME]" if p.get("runtime_gaming") else ""
        cves = p.get("cves") or []
        cve_tag = ""
        if cves:
            cve_labels = ", ".join(
                f"{c['id']} ({c.get('severity', 'HIGH')})" for c in cves[:3]
            )
            extra = f" +{len(cves) - 3}" if len(cves) > 3 else ""
            cve_tag = f" [!] CVE: {cve_labels}{extra}"
        righe.append(f"  - {p['nome']} ({p['id']}): {p['versione']} -> {p['disponibile']}{tag}{cve_tag}")
    if len(agg) > 15:
        righe.append(f"  ... e altri {len(agg) - 15} pacchetti.")

    if bloat:
        righe.append(f"Bloatware UWP rimovibile (allowlist sicura, {len(bloat)} rilevati):")
        for b in bloat:
            righe.append(f"  - {b['nome']} ({b['id']})")
    else:
        righe.append("Bloatware UWP (allowlist sicura): nessuno rilevato ●.")
    righe.append("")
    gui.root.after(0, gui.aggiungi_testo, "Sistema", "\n".join(righe))

    avviso_cve = (
        f"\n[!] ATTENZIONE SICUREZZA: rilevati {pkg_cve} pacchetti con {cve_total} CVE note "
        "risolte dalle nuove versioni.\n"
        if cve_total > 0
        else "\n"
    )
    if agg and gui._chiedi_conferma_utente(
        "Winget — Aggiornamento app e runtime",
        f"Trovati {up_info.get('totale', len(agg))} pacchetti aggiornabili tramite Microsoft Winget."
        f"{avviso_cve}\n"
        "Vuoi eseguire ora 'winget upgrade --all' in modalità silenziosa?",
    ):
        msg_up = tools.aggiorna_app_winget("all")
        gui.root.after(0, gui.aggiungi_testo, "Sistema", f"{msg_up}\n")
