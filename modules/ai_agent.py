# Copyright (c) 2026 Elpool95
# SPDX-License-Identifier: MIT

import importlib
import psutil
from config import settings
from modules import tools, windows_events


class _LazyModuleProxy:
    """Proxy leggero per importare google.genai on-demand solo al primo utilizzo effettivo (risparmia ~40-55 MB RAM all'avvio)."""

    def __init__(self, module_name: str):
        object.__setattr__(self, "_module_name", module_name)
        object.__setattr__(self, "_mod", None)

    def _load(self):
        mod = object.__getattribute__(self, "_mod")
        if mod is None:
            mod = importlib.import_module(object.__getattribute__(self, "_module_name"))
            object.__setattr__(self, "_mod", mod)
        return mod

    def __getattr__(self, item: str):
        return getattr(self._load(), item)

    def __setattr__(self, key: str, value):
        setattr(self._load(), key, value)

    def __delattr__(self, item: str):
        delattr(self._load(), item)


genai = _LazyModuleProxy("google.genai")
types = _LazyModuleProxy("google.genai.types")


class GeminiAgent:
    _MAX_HISTORY_ITEMS = 40

    def __init__(self, confirm_callback=None, hw_info: dict | None = None, lazy: bool = False):
        self.client = None
        self.chat = None
        self.errore_init = None
        self.modello_corrente = settings.GEMINI_MODEL
        self.confirm_callback = confirm_callback
        self._hw_info = dict(hw_info) if isinstance(hw_info, dict) else {}
        self._config_chat = None
        if not lazy:
            self._inizializza(settings.GEMINI_MODEL)

    @staticmethod
    def _nota_uac() -> str:
        """Restituisce l'indicazione UAC coerente con i privilegi correnti del processo."""
        if tools.e_amministratore():
            return "Verrà eseguito con privilegi Admin (zero UAC)."
        return "Richiederà 1 conferma UAC (User Account Control)."

    def _richiedi_conferma(self, descrizione: str) -> bool:
        """Richiede conferma esplicita lato codice (Human-in-the-Loop) se un callback è configurato."""
        if self.confirm_callback is None:
            return True
        try:
            return bool(self.confirm_callback(descrizione))
        except Exception:
            return False

    def _esegui_con_hitl(self, descrizione: str, fn, *args, **kwargs):
        if not self._richiedi_conferma(descrizione):
            return "Operazione annullata dall'utente."
        return fn(*args, **kwargs)

    def _costruisci_tools(self) -> list:
        def disabilita_app_avvio(nome_app: str, tipo: str = "auto") -> str:
            """Disabilita in modo reversibile un'app dall'avvio automatico (Registro HKCU/HKLM, Cartella Startup o Task). tipo: 'auto', 'registro', 'cartella', 'task'."""
            tipo_lbl = str(tipo or "auto").strip().lower()
            return self._esegui_con_hitl(
                f"Disabilitare '{nome_app}' dall'avvio automatico (tipo: {tipo_lbl}, con backup reversibile)?\n{self._nota_uac()}",
                tools.disabilita_app_avvio,
                nome_app,
                tipo=tipo,
            )

        def ripristina_app_avvio(nome_app: str = "") -> str:
            """Ripristina una voce specifica (o tutte se vuoto) salvata nel backup dell'avvio automatico previa conferma utente."""
            target_lbl = f"'{nome_app}'" if str(nome_app or "").strip() else "tutte le voci salvate nel backup"
            return self._esegui_con_hitl(
                f"Ripristinare {target_lbl} nell'avvio automatico di Windows?\n{self._nota_uac()}",
                tools.ripristina_app_avvio,
                nome_app or None,
            )

        def termina_processo(target: str) -> str:
            """Termina in modo sicuro un processo dato PID o nome esatto previa conferma utente."""
            return self._esegui_con_hitl(
                f"Terminare il processo '{target}'?",
                tools.termina_processo,
                target,
            )

        def attiva_modalita_prestazioni() -> str:
            """Attiva il piano Prestazioni Eccellenti e chiude app non protette previa conferma utente."""
            return self._esegui_con_hitl(
                "Attivare la Modalità Prestazioni e chiudere le app non essenziali?",
                tools.attiva_modalita_prestazioni,
            )

        def blocca_lhm_da_lan() -> str:
            """Crea una regola Windows Firewall per bloccare la porta 8085 di LHM dalla LAN previa conferma utente."""
            return self._esegui_con_hitl(
                f"Creare una regola Windows Firewall per bloccare l'accesso esterno alla porta 8085 di LibreHardwareMonitor?\n{self._nota_uac()}",
                tools.blocca_lhm_da_lan,
            )

        def esegui_trim_ssd(lettera: str = "C") -> str:
            """Esegue il comando TRIM (ReTrim) su un'unità SSD Windows (es. 'C') previa conferma utente."""
            lettera_disp = str(lettera or "").strip().rstrip(":\\").upper() or "?"
            return self._esegui_con_hitl(
                f"Eseguire il comando TRIM (ReTrim SSD) sull'unità {lettera_disp}:?\n{self._nota_uac()}",
                tools.esegui_trim_ssd,
                lettera,
            )

        def gestisci_cache_e_temp(
            azione: str = "analizza",
            chiavi: list[str] | None = None,
            includi_winsxs: bool = False,
        ) -> str | dict:
            """Analizza o pulisce cache sicure e avanzate. azione: 'analizza', 'pulisci_cache_c', 'pulisci_temp', 'analizza_avanzato', 'pulisci_avanzato' o 'pulisci_winsxs'."""
            act = str(azione or "analizza").strip().lower()
            if act == "pulisci_cache_c":
                if not self._richiedi_conferma(
                    "Eseguire la pulizia mirata delle cache sicure su C: (DirectX Shader Cache, NVIDIA DX/GLCache, Temp)?"
                ):
                    return "Operazione annullata dall'utente."
                return tools.pulisci_cache_mirata_c()["messaggio"]
            if act == "pulisci_temp":
                return self._esegui_con_hitl(
                    "Eliminare i file temporanei non in uso dalla cartella TEMP?",
                    tools.pulisci_file_temporanei,
                )
            if act == "analizza_avanzato":
                return tools.analizza_storage_avanzato()
            if act == "pulisci_avanzato":
                sel = ", ".join(chiavi) if chiavi else "tutte le categorie rilevate"
                extra = " + pulizia WinSxS (DISM)" if includi_winsxs else ""
                if not self._richiedi_conferma(
                    f"Eseguire la pulizia storage avanzata opt-in ({sel}{extra})?\n{self._nota_uac()}"
                ):
                    return "Operazione annullata dall'utente."
                return tools.pulisci_storage_avanzato(chiavi=chiavi, includi_winsxs=includi_winsxs)["messaggio"]
            if act == "pulisci_winsxs":
                if not self._richiedi_conferma(
                    "Avviare la pulizia dei componenti Windows obsoleti (WinSxS) con DISM /StartComponentCleanup? "
                    f"Può richiedere alcuni minuti.\n{self._nota_uac()}"
                ):
                    return "Operazione annullata dall'utente."
                return tools.pulisci_winsxs_dism()["messaggio"]
            return tools.analizza_cache_pulibili_c()

        def gestisci_rete_gaming(azione: str = "stato", dns_preset: str = "cloudflare") -> str | dict:
            """Gestisce Net Tuning (No Network Throttling, Nagle OFF, NIC EEE/Interrupt Moderation OFF) e DNS. azione: 'stato', 'attiva', 'ripristina', 'stato_dns', 'flush_dns', 'imposta_dns'."""
            act = str(azione or "stato").strip().lower()
            if act == "attiva":
                return self._esegui_con_hitl(
                    "Attivare Net Tuning (NetworkThrottlingIndex OFF, Nagle OFF, EEE/Interrupt Moderation NIC OFF)?\n"
                    f"{self._nota_uac()} Modifica completamente reversibile.",
                    tools.attiva_ottimizzazione_rete,
                )
            if act == "ripristina":
                return self._esegui_con_hitl(
                    "Ripristinare le impostazioni di rete Windows predefinite (Net Tuning OFF)?\n"
                    f"{self._nota_uac()}",
                    tools.ripristina_ottimizzazione_rete,
                )
            if act == "stato_dns":
                return tools.stato_dns_attivo()
            if act == "flush_dns":
                return tools.svuota_cache_dns()
            if act == "imposta_dns":
                return self._esegui_con_hitl(
                    f"Impostare il DNS rapido '{dns_preset}' sulla scheda di rete attiva e svuotare la cache DNS?\n"
                    f"{self._nota_uac()}",
                    tools.imposta_dns_rapido,
                    preset=dns_preset,
                )
            return tools.stato_ottimizzazione_rete()

        def gestisci_win_gaming_tuning(
            azione: str = "stato",
            disabilita_mpo: bool = False,
            msi_target: str = "tutti",
        ) -> str | dict:
            """Gestisce MMCSS Tasks\\Games, CPU Core Parking OFF, GameDVR OFF, MPO, MSI Mode, Accelerazione Mouse e UX Win11. azione: 'stato', 'attiva', 'ripristina', 'mpo_off', 'mpo_on', 'msi_attiva', 'msi_ripristina', 'mouse_accel_off', 'mouse_accel_on', 'ux_stato', 'taskbar_end_task_on', 'taskbar_end_task_off', 'menu_classico_on', 'menu_classico_off'."""
            act = str(azione or "stato").strip().lower()
            if act == "attiva":
                extra_mpo = " + MPO OFF (riavvio PC)" if disabilita_mpo else ""
                return self._esegui_con_hitl(
                    f"Attivare Win Gaming Tuning (MMCSS Tasks\\Games, CPU Core Parking OFF, GameDVR OFF{extra_mpo})?\n"
                    f"{self._nota_uac()} Modifica completamente reversibile.",
                    tools.attiva_win_gaming_tuning,
                    disabilita_mpo=disabilita_mpo,
                )
            if act == "ripristina":
                return self._esegui_con_hitl(
                    "Ripristinare Win Gaming Tuning (MMCSS Games, CPU Core Parking, GameDVR, MPO) ai default Windows?\n"
                    f"{self._nota_uac()}",
                    tools.ripristina_win_gaming_tuning,
                )
            if act in ("mpo_off", "mpo_on"):
                dis_mpo = act == "mpo_off"
                verbo = "Disabilitare" if dis_mpo else "Riabilitare"
                return self._esegui_con_hitl(
                    f"{verbo} MPO (Multi-Plane Overlay) in Windows?\n{self._nota_uac()} Richiede un riavvio del PC.",
                    tools.toggle_mpo_windows,
                    disabilita=dis_mpo,
                )
            if act == "msi_attiva":
                return self._esegui_con_hitl(
                    f"Abilitare MSI Mode (Message Signaled Interrupts) su '{msi_target}' (GPU/NIC) per ridurre la latenza DPC?\n"
                    f"{self._nota_uac()} Richiede un riavvio del PC ed è reversibile al 100%.",
                    tools.attiva_msi_mode_dispositivi,
                    target=msi_target,
                )
            if act == "msi_ripristina":
                return self._esegui_con_hitl(
                    f"Ripristinare i valori MSI Mode originali su GPU/NIC?\n{self._nota_uac()}",
                    tools.ripristina_msi_mode_dispositivi,
                )
            if act in ("mouse_accel_off", "mouse_accel_on"):
                abilita = act == "mouse_accel_on"
                verbo = "Attivare" if abilita else "Disattivare"
                if not self._richiedi_conferma(f"{verbo} l'accelerazione mouse di Windows ('Aumenta precisione puntatore')?"):
                    return "Operazione annullata dall'utente."
                ok, _ = tools.imposta_accelerazione_mouse_windows(abilita)
                return f"Accelerazione mouse Windows {'attivata ○' if abilita else 'disattivata (1:1 raw) ●'}." if ok else "Impossibile modificare l'accelerazione mouse."
            if act == "ux_stato":
                return tools.stato_ux_win11_tweaks()
            if act in ("taskbar_end_task_on", "taskbar_end_task_off"):
                abilita = act == "taskbar_end_task_on"
                return self._esegui_con_hitl(
                    f"{'Attivare' if abilita else 'Disattivare'} 'Termina attività' dal tasto destro sulla taskbar (HKCU, zero UAC)?",
                    tools.imposta_taskbar_end_task,
                    abilita=abilita,
                )
            if act in ("menu_classico_on", "menu_classico_off"):
                abilita = act == "menu_classico_on"
                return self._esegui_con_hitl(
                    f"{'Attivare' if abilita else 'Ripristinare'} il menu contestuale classico Windows 11 (HKCU, zero UAC)?",
                    tools.imposta_menu_classico_win11,
                    abilita=abilita,
                )
            return tools.stato_win_gaming_tuning()

        def gestisci_ram_windows_lite(azione: str = "stato", includi_policy_sistema: bool = True) -> str | dict:
            """Gestisce RAM & Windows Lite, Working Set, Standby List e Memory Compression. azione: 'stato', 'attiva', 'ripristina', 'working_set', 'stato_standby', 'pulisci_standby', 'stato_compressione', 'compressione_off' o 'compressione_on'."""
            act = str(azione or "stato").strip().lower()
            if act == "attiva":
                if not includi_policy_sistema:
                    nota_uac = " (zero UAC)"
                elif tools.e_amministratore():
                    nota_uac = " (Admin, zero UAC per le Policy HKLM)"
                else:
                    nota_uac = " (richiederà 1 conferma UAC per le Policy HKLM)"
                return self._esegui_con_hitl(
                    f"Attivare RAM & Windows Lite (Widget OFF, App UWP in background OFF, Search Highlights OFF, Edge/Chrome Memory Saver ON)?{nota_uac}",
                    tools.attiva_ram_windows_lite,
                    includi_policy_sistema=includi_policy_sistema,
                )
            if act == "ripristina":
                return self._esegui_con_hitl(
                    "Ripristinare RAM & Windows Lite (Widget, App UWP background, Search Highlights, Edge/Chrome) ai valori Windows originali?",
                    tools.ripristina_ram_windows_lite,
                )
            if act == "working_set":
                if not self._richiedi_conferma(
                    "Ridurre il Working Set RAM dei processi background non protetti per liberare RAM fisica (senza chiudere app)?"
                ):
                    return "Operazione annullata dall'utente."
                return tools.riduci_working_set_background()["messaggio"]
            if act == "stato_standby":
                return tools.leggi_memoria_standby()
            if act == "pulisci_standby":
                if not self._richiedi_conferma(
                    f"Svuotare la Standby List RAM (stile ISLC)?\n{self._nota_uac()}"
                ):
                    return "Operazione annullata dall'utente."
                return tools.pulisci_standby_list_ram(consenti_uac=True)["messaggio"]
            if act == "stato_compressione":
                return tools.stato_memory_compression()
            if act in ("compressione_off", "compressione_on"):
                abilita = act == "compressione_on"
                verbo = "Riattivare" if abilita else "Disabilitare (solo con >= 16 GB RAM)"
                return self._esegui_con_hitl(
                    f"{verbo} Windows Memory Compression (MMAgent)?\n{self._nota_uac()}",
                    tools.imposta_memory_compression,
                    abilita=abilita,
                )
            return tools.stato_ram_windows_lite()

        def gestisci_game_mode_windows(azione: str = "stato") -> str | dict:
            """Gestisce Windows Game Mode e Optimizations for Windowed Games in HKCU (zero UAC). azione: 'stato', 'attiva' o 'ripristina'."""
            act = str(azione or "stato").strip().lower()
            if act == "attiva":
                return self._esegui_con_hitl(
                    "Attivare Windows Game Mode (AutoGameModeEnabled=1) e Optimizations for Windowed Games (SwapEffectUpgradeEnable=1)?",
                    tools.attiva_game_mode_windows,
                )
            if act == "ripristina":
                return self._esegui_con_hitl(
                    "Ripristinare Windows Game Mode e Optimizations for Windowed Games allo stato originale?",
                    tools.ripristina_game_mode_windows,
                )
            return tools.stato_game_mode_windows()

        def gestisci_componenti_background_uwp(azione: str = "stato") -> str | dict:
            """Gestisce autorizzazioni background UWP (Phone Link, Widget, Bing, ecc.) in HKCU (zero UAC). azione: 'stato', 'disattiva' o 'ripristina'."""
            act = str(azione or "stato").strip().lower()
            if act == "disattiva":
                return self._esegui_con_hitl(
                    "Impostare su 'Mai' le autorizzazioni in background dei componenti non essenziali "
                    "(Phone Link, CrossDevice, Widget, Bing, Edge Game Assist, Feedback Hub, ecc.)? Zero UAC e 100% reversibile.",
                    tools.imposta_componenti_background_mai,
                )
            if act == "ripristina":
                return self._esegui_con_hitl(
                    "Ripristinare le autorizzazioni in background originali dei componenti UWP modificati?",
                    tools.ripristina_componenti_background_uwp,
                )
            return tools.stato_componenti_background_uwp()

        def gestisci_defender_scan_tuning(
            azione: str = "stato",
            max_cpu_pct: int = 20,
            percorso: str = "",
        ) -> str | dict:
            """Gestisce limite CPU/LowCpuPriority Windows Defender (10-50%, solo idle) ed esclusioni cartelle opt-in. azione: 'stato', 'attiva', 'ripristina', 'lista_esclusioni', 'aggiungi_esclusione' o 'rimuovi_esclusione'."""
            act = str(azione or "stato").strip().lower()
            if act == "attiva":
                return self._esegui_con_hitl(
                    f"Ottimizzare le scansioni Windows Defender (CPU max {max_cpu_pct}%, priorità bassa, scansioni solo a PC inattivo, protezione in tempo reale sempre attiva)?\n"
                    f"{self._nota_uac()} Modifica completamente reversibile.",
                    tools.attiva_defender_scan_tuning,
                    max_cpu_pct=max_cpu_pct,
                )
            if act == "ripristina":
                return self._esegui_con_hitl(
                    f"Ripristinare i parametri di scansione Windows Defender ai valori originali?\n{self._nota_uac()}",
                    tools.ripristina_defender_scan_tuning,
                )
            if act == "lista_esclusioni":
                return tools.stato_esclusioni_defender()
            if act == "aggiungi_esclusione":
                return self._esegui_con_hitl(
                    f"ATTENZIONE: escludere '{percorso}' dalla scansione in tempo reale di Windows Defender?\n"
                    f"Usare solo per cartelle fidate (es. librerie giochi o .venv). {self._nota_uac()}",
                    tools.aggiungi_esclusione_defender,
                    percorso,
                )
            if act == "rimuovi_esclusione":
                return self._esegui_con_hitl(
                    f"Rimuovere '{percorso}' dalle esclusioni di Windows Defender?\n{self._nota_uac()}",
                    tools.rimuovi_esclusione_defender,
                    percorso,
                )
            return tools.stato_defender_scan_tuning()

        def gestisci_porte_inutilizzate(azione: str = "scansiona", includi_opzionali: bool = False) -> str | dict:
            """Scansiona o gestisce porte e controller hardware inutilizzati sulla scheda madre (COM/LPT, KDNIC, NVIDIA Virtual Audio, opzionali). azione: 'scansiona', 'disabilita' o 'ripristina'."""
            act = str(azione or "scansiona").strip().lower()
            if act == "disabilita":
                extra_opz = " (inclusi dispositivi opzionali come audio HDMI/WAN Miniport)" if includi_opzionali else ""
                return self._esegui_con_hitl(
                    f"Disabilitare in sicurezza le porte/controller inutilizzati rilevati sulla scheda madre{extra_opz}?\n"
                    f"{self._nota_uac()} Tutte le modifiche sono salvate e reversibili al 100%.",
                    tools.disabilita_porte_inutilizzate,
                    includi_opzionali=includi_opzionali,
                )
            if act == "ripristina":
                return self._esegui_con_hitl(
                    f"Riabilitare tutte le porte/controller hardware disabilitati in precedenza?\n{self._nota_uac()}",
                    tools.ripristina_porte_inutilizzate,
                )
            return tools.scansiona_porte_inutilizzate()

        def ottimizza_disco(lettera: str = "C", modalita: str = "auto") -> str | dict:
            """Analizza o ottimizza uno o tutti i dischi Windows (defrag HDD, TRIM SSD, NTFS tuning, ibernazione hiberfil.sys). lettera: es. 'D', 'C' o 'TUTTI'; modalita: 'auto', 'defrag', 'trim', 'analizza', 'ntfs_stato', 'ntfs_attiva', 'ntfs_ripristina', 'hibernation_status', 'hibernation_off', 'hibernation_on'."""
            mod = str(modalita or "auto").strip().lower()
            if mod == "analizza":
                return tools.analizza_ottimizzazione_disco(lettera)
            if mod == "ntfs_stato":
                return tools.stato_ntfs_tuning()
            if mod == "hibernation_status":
                return tools.stato_ibernazione()
            if mod in ("hibernation_off", "hibernation_on"):
                abilita = mod == "hibernation_on"
                verbo = "Riattivare" if abilita else "Disattivare (liberando spazio da C:\\hiberfil.sys)"
                return self._esegui_con_hitl(
                    f"{verbo} l'ibernazione Windows?\n{self._nota_uac()}",
                    tools.imposta_ibernazione,
                    abilita=abilita,
                )
            if mod == "ntfs_attiva":
                return self._esegui_con_hitl(
                    f"Disabilitare NTFS LastAccessUpdate e creazione nomi brevi 8.3 (NTFS SSD Tuning)?\n{self._nota_uac()}",
                    tools.attiva_ntfs_tuning,
                )
            if mod == "ntfs_ripristina":
                return self._esegui_con_hitl(
                    f"Ripristinare i valori originali NTFS LastAccessUpdate e 8.3?\n{self._nota_uac()}",
                    tools.ripristina_ntfs_tuning,
                )
            raw_l = str(lettera or "C").strip().upper()
            target_desc = (
                "tutti i dischi montati"
                if raw_l in ("TUTTI", "ALL", "*")
                else f"unità {raw_l.rstrip(':\\\\') or '?'}:"
            )
            op_desc = {
                "defrag": "deframmentazione (HDD)",
                "trim": "TRIM / ReTrim (SSD)",
            }.get(mod, "ottimizzazione automatica media-aware (TRIM su SSD / deframmentazione su HDD)")
            return self._esegui_con_hitl(
                f"Eseguire {op_desc} su {target_desc}?\n{self._nota_uac()}",
                tools.ottimizza_disco,
                lettera=lettera,
                modalita=modalita,
            )

        def audit_driver_e_hardware() -> dict:
            """Esegue un audit completo di BIOS, driver GPU, errori Gestione Dispositivi, profilo RAM XMP/EXPO e salute dischi."""
            return tools.audit_driver_e_hardware()

        def gestisci_punto_ripristino(azione: str = "lista", descrizione: str = "PC Agent AI - Pre-Tuning") -> str | dict:
            """Elenca o crea un Punto di Ripristino Windows pre-tuning. azione: 'lista' o 'crea'."""
            act = str(azione or "lista").strip().lower()
            if act == "crea":
                if not self._richiedi_conferma(
                    f"Creare un Punto di Ripristino di Windows ('{descrizione}')?\n{self._nota_uac()}"
                ):
                    return "Operazione annullata dall'utente."
                return tools.crea_punto_ripristino(descrizione)["messaggio"]
            return tools.elenca_punti_ripristino()

        def esegui_fix_sistema(azione: str = "check_health") -> str:
            """Esegue un fix guidato Windows non distruttivo ('check_health', 'scan_health', 'restore_health', 'sfc', 'winsock_reset') previa conferma utente."""
            if not self._richiedi_conferma(
                f"Eseguire il ripristino/verifica di sistema '{azione}'?\n{self._nota_uac()}"
            ):
                return "Operazione annullata dall'utente."
            return tools.esegui_fix_sistema(azione=azione)["messaggio"]

        def gestisci_driver_gpu(azione: str = "stato", modalita: str = "solo_vecchi") -> str | dict:
            """Scansiona o pulisce i vecchi driver GPU nel Driver Store (stile DDU nativo) e gestisce il blocco driver Windows Update. azione: 'stato', 'pulisci', 'blocca_wu', 'sblocca_wu'; modalita: 'solo_vecchi' (sicuro) o 'ddu_completo'."""
            act = str(azione or "stato").strip().lower()
            if act == "stato":
                return tools.scansiona_driver_gpu_store()
            if act == "blocca_wu":
                if not self._richiedi_conferma(
                    f"Bloccare l'installazione automatica dei driver da Windows Update?\n{self._nota_uac()}"
                ):
                    return "Operazione annullata dall'utente."
                return tools.imposta_blocco_driver_wu(blocca=True)
            if act == "sblocca_wu":
                if not self._richiedi_conferma(
                    f"Ripristinare l'installazione automatica dei driver da Windows Update?\n{self._nota_uac()}"
                ):
                    return "Operazione annullata dall'utente."
                return tools.imposta_blocco_driver_wu(blocca=False)
            if act == "pulisci":
                mod = str(modalita or "solo_vecchi").strip().lower()
                if mod not in ("solo_vecchi", "ddu_completo"):
                    return f"Modalità pulizia GPU non valida: '{modalita}'. Usa 'solo_vecchi' o 'ddu_completo'."
                avviso = (
                    "ATTENZIONE: 'ddu_completo' rimuove TUTTI i driver GPU (anche quello attivo) e richiede riavvio + reinstallazione driver."
                    if mod == "ddu_completo"
                    else "Rimuove SOLO i vecchi pacchetti driver GPU inutilizzati dal Driver Store, pulisce la cache shader e blocca le sovrascritture di Windows Update."
                )
                if not self._richiedi_conferma(f"Avviare pulizia driver GPU ({mod})?\n{avviso}\n{self._nota_uac()}"):
                    return "Operazione annullata dall'utente."
                return tools.pulisci_driver_vecchi_gpu(modalita=mod)["messaggio"]
            return f"Azione non valida: '{azione}'. Usa 'stato', 'pulisci', 'blocca_wu' o 'sblocca_wu'."

        def gestisci_app_winget(azione: str = "lista_aggiornamenti", package_id: str = "") -> str | dict:
            """Gestisce aggiornamenti app/runtime e debloat UWP sicuro tramite Winget. azione: 'lista_aggiornamenti', 'aggiorna', 'lista_bloatware', 'rimuovi_bloatware'."""
            act = str(azione or "lista_aggiornamenti").strip().lower()
            if act == "lista_aggiornamenti":
                return tools.elenca_aggiornamenti_winget()
            if act == "lista_bloatware":
                return tools.elenca_bloatware_installato()
            if act == "aggiorna":
                target = str(package_id or "").strip() or "tutti i pacchetti aggiornabili"
                return self._esegui_con_hitl(
                    f"Aggiornare '{target}' tramite Microsoft Winget?",
                    tools.aggiorna_app_winget,
                    package_id=package_id,
                )
            if act == "rimuovi_bloatware":
                return self._esegui_con_hitl(
                    f"Disinstallare l'app UWP '{package_id}' (solo allowlist curata) tramite Winget?",
                    tools.rimuovi_bloatware_winget,
                    package_id=package_id,
                )
            return f"Azione winget non valida: '{azione}'."

        return [
            tools.analizza_sistema,
            tools.leggi_sensori_cpu,
            tools.monitora_gpu,
            tools.monitora_archiviazione,
            tools.stato_salute_dischi,
            tools.analizza_spazio_disco,
            tools.info_banchi_ram,
            audit_driver_e_hardware,
            tools.info_rete_attiva,
            tools.misura_ping,
            tools.diagnostica_latenza_rete,
            tools.analizza_processi_rete,
            tools.stato_ottimizzazioni_gaming,
            tools.stato_msi_mode_dispositivi,
            tools.info_versioni_sistema,
            tools.piano_energetico_attivo,
            windows_events.tool_leggi_errori_windows,
            windows_events.tool_diagnostica_sospensione_schermo,
            tools.stato_sicurezza_lhm,
            tools.elenca_app_avvio,
            disabilita_app_avvio,
            ripristina_app_avvio,
            termina_processo,
            attiva_modalita_prestazioni,
            tools.ripristina_modalita_bilanciata,
            blocca_lhm_da_lan,
            esegui_trim_ssd,
            gestisci_cache_e_temp,
            gestisci_rete_gaming,
            gestisci_win_gaming_tuning,
            gestisci_ram_windows_lite,
            gestisci_game_mode_windows,
            gestisci_componenti_background_uwp,
            gestisci_defender_scan_tuning,
            gestisci_porte_inutilizzate,
            gestisci_punto_ripristino,
            esegui_fix_sistema,
            gestisci_driver_gpu,
            ottimizza_disco,
            gestisci_app_winget,
        ]

    def _costruisci_config(self):
        cpu_nome = self._hw_info.get("cpu") or tools.info_cpu_nome()
        cpu_core = psutil.cpu_count(logical=False) or psutil.cpu_count() or "?"
        ram_gb = round(psutil.virtual_memory().total / (1024**3))
        gpu_nome = self._hw_info.get("gpu") or tools.monitora_gpu().get("gpu", "GPU non rilevata")
        win_ver = self._hw_info.get("windows") or tools.info_versioni_sistema().get("windows", "Windows")

        istruzioni = (
            f"Sei un Agent AI di ottimizzazione per {win_ver} su un PC con {cpu_nome} ({cpu_core} core), "
            f"{ram_gb} GB di RAM e {gpu_nome}. Rispondi in italiano in modo conciso e pratico. "
            "Usa gli strumenti disponibili per analizzare CPU/RAM/banchi RAM/ventole, monitorare la GPU, "
            "controllare dischi, salute S.M.A.R.T., cache/temp/storage avanzato e WinSxS (gestisci_cache_e_temp) ed eseguire analisi frammentazione, TRIM SSD o deframmentazione HDD (ottimizza_disco / esegui_trim_ssd), "
            "eseguire l'audit driver/BIOS/Gestione Dispositivi/XMP RAM (audit_driver_e_hardware), gestire avvio automatico e ripristini (elenca_app_avvio, disabilita_app_avvio, ripristina_app_avvio), "
            "verificare rete, ping, jitter, processi che usano la rete, stato aggregato gaming (stato_ottimizzazioni_gaming), "
            "Net Tuning e DNS rapido/Flush DNS (gestisci_rete_gaming), Game Mode Windows (gestisci_game_mode_windows), Win Gaming/MPO/MSI Mode GPU/NIC (gestisci_win_gaming_tuning), "
            "RAM & Windows Lite / Working Set (gestisci_ram_windows_lite), componenti UWP (gestisci_componenti_background_uwp), Defender (gestisci_defender_scan_tuning), "
            "porte/controller scheda madre inutilizzati (gestisci_porte_inutilizzate), punti di ripristino Windows (gestisci_punto_ripristino), pulizia nativa driver GPU stile DDU e blocco driver Windows Update (gestisci_driver_gpu) e fix integrità Windows/rete (esegui_fix_sistema). "
            "Prima di applicare modifiche profonde su registro, driver o porte, puoi proporre di creare un punto di ripristino con gestisci_punto_ripristino('crea'). "
            "Quando l'utente segnala lag o ping alto, usa diagnostica_latenza_rete, analizza_processi_rete e gestisci_rete_gaming('stato'); "
            "quando segnala stutter/micro-stutter, usa gestisci_win_gaming_tuning('stato'), gestisci_game_mode_windows('stato') e stato_msi_mode_dispositivi. "
            "Quando segnala errori Windows, schermate nere, crash o sospensione anomala dello schermo/PC, usa tool_leggi_errori_windows e tool_diagnostica_sospensione_schermo. "
            "Non chiudere né suggerire mai di disabilitare i processi protetti configurati (es. Riot Vanguard, Riot Client, Discord, Steam). "
            "Prima di applicare azioni mutative, chiedi sempre conferma esplicita all'utente."
        )
        cfg_kwargs: dict = {
            "system_instruction": istruzioni,
            "tools": self._costruisci_tools(),
            "temperature": 0.2,
        }
        thinking_cls = getattr(types, "ThinkingConfig", None)
        if thinking_cls is not None:
            cfg_kwargs["thinking_config"] = thinking_cls(thinking_level="LOW")
        return types.GenerateContentConfig(**cfg_kwargs)

    def _inizializza(self, modello: str, history=None):
        try:
            if self.client is None:
                http_kwargs: dict = {"timeout": settings.GEMINI_TIMEOUT_MS}
                retry_cls = getattr(types, "HttpRetryOptions", None)
                if retry_cls is not None:
                    http_kwargs["retry_options"] = retry_cls(attempts=1)
                self.client = genai.Client(http_options=types.HttpOptions(**http_kwargs))
            if self._config_chat is None:
                self._config_chat = self._costruisci_config()
            kwargs = {"model": modello, "config": self._config_chat}
            if history:
                kwargs["history"] = history
            self.chat = self.client.chats.create(**kwargs)
            self.modello_corrente = modello
            self.errore_init = None
        except Exception as e:
            self.chat = None
            self.errore_init = str(e)

    _FALLBACK_ERROR_TOKENS = (
        "500", "502", "503", "504", "429", "404",
        "UNAVAILABLE", "OVERLOADED", "NOT_FOUND", "INTERNAL",
        "RESOURCE_EXHAUSTED", "DEADLINE_EXCEEDED",
        "TIMED OUT", "TIMEOUT", "READERROR", "REMOTEPROTOCOLERROR", "CONNECTION RESET",
    )

    def _esegui_con_fallback(self, invia_fn, on_retry=None) -> str:
        """Esegue invia_fn() con fallback automatico tra modelli Gemini preservando la cronologia."""
        if self.chat is None:
            self._inizializza(self.modello_corrente)
            if self.chat is None:
                return f"Agent AI non disponibile (controlla connessione o API key): {self.errore_init}"

        ordine_modelli = [self.modello_corrente] + [
            m for m in [settings.GEMINI_MODEL, *settings.GEMINI_FALLBACK_MODELS] if m != self.modello_corrente
        ]

        ultimo_errore = ""
        for modello in ordine_modelli:
            if modello != self.modello_corrente:
                if on_retry:
                    on_retry(f"Server occupato su {self.modello_corrente}, passaggio a {modello}...")
                try:
                    cronologia = self.chat.get_history() if self.chat else None
                    if isinstance(cronologia, list) and len(cronologia) > self._MAX_HISTORY_ITEMS:
                        cronologia = cronologia[-self._MAX_HISTORY_ITEMS:]
                except Exception:
                    cronologia = None
                self._inizializza(modello, history=cronologia)
                if self.chat is None:
                    ultimo_errore = self.errore_init or "Errore inizializzazione fallback"
                    continue

            ok, risultato, puo_fallback = invia_fn()
            if ok:
                return risultato
            ultimo_errore = risultato
            err_up = str(risultato).upper()
            if (
                puo_fallback
                and "INVALID_ARGUMENT" in err_up
                and "THINKING" in err_up
                and getattr(self._config_chat, "thinking_config", None) is not None
            ):
                self._config_chat.thinking_config = None
                try:
                    cronologia = self.chat.get_history() if self.chat else None
                except Exception:
                    cronologia = None
                self._inizializza(self.modello_corrente, history=cronologia)
                if self.chat is not None:
                    ok2, res2, _ = invia_fn()
                    if ok2:
                        return res2
                    ultimo_errore = res2
                    err_up = str(res2).upper()
            if puo_fallback and any(cod in err_up for cod in self._FALLBACK_ERROR_TOKENS):
                continue
            return f"Errore: {risultato}"

        return f"Tutti i modelli Gemini risultano temporaneamente occupati. Ultimo errore: {ultimo_errore}"

    def invia(self, testo: str, on_retry=None) -> str:
        def _run():
            try:
                risposta = self.chat.send_message(testo)
                return True, (risposta.text or "Nessuna risposta testuale ricevuta."), False
            except Exception as e:
                return False, str(e), True

        return self._esegui_con_fallback(_run, on_retry=on_retry)

    def invia_stream(self, testo: str, on_chunk=None, on_retry=None) -> str:
        """Invia un messaggio in streaming chiamando on_chunk(delta) in tempo reale, con fallback automatico tra modelli."""
        def _run():
            parti: list[str] = []
            try:
                for chunk in self.chat.send_message_stream(testo):
                    delta = getattr(chunk, "text", None) or ""
                    if delta:
                        parti.append(delta)
                        if on_chunk:
                            on_chunk(delta)
                return True, ("".join(parti) or "Nessuna risposta testuale ricevuta."), False
            except Exception as e:
                if parti:
                    return True, "".join(parti), False
                return False, str(e), True

        return self._esegui_con_fallback(_run, on_retry=on_retry)