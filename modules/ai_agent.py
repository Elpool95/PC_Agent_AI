# Copyright (c) 2026 Elpool95
# SPDX-License-Identifier: MIT

import importlib
import os
import psutil
import config.settings as settings
from modules import tools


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
    def __init__(self, confirm_callback=None, hw_info: dict | None = None, lazy: bool = False):
        self.client = None
        self.chat = None
        self.errore_init = None
        self.modello_corrente = settings.GEMINI_MODEL
        self.confirm_callback = confirm_callback
        self._hw_info = dict(hw_info) if isinstance(hw_info, dict) else {}
        self._config_chat = None
        if not (lazy and not os.environ.get("GEMINI_API_KEY", "").strip()):
            self._inizializza(settings.GEMINI_MODEL)

    def _richiedi_conferma(self, descrizione: str) -> bool:
        """Richiede conferma esplicita lato codice (Human-in-the-Loop) se un callback è configurato."""
        if self.confirm_callback is None:
            return True
        try:
            return bool(self.confirm_callback(descrizione))
        except Exception:
            return False

    def _costruisci_tools(self) -> list:
        def disabilita_app_avvio(nome_app: str) -> str:
            """Rimuove un'app dall'avvio automatico dell'utente corrente (HKCU Run) previa conferma utente."""
            if not self._richiedi_conferma(f"Rimuovere '{nome_app}' dalle app all'avvio automatico?"):
                return "Operazione annullata dall'utente."
            return tools.disabilita_app_avvio(nome_app)

        def termina_processo(target: str) -> str:
            """Termina in modo sicuro un processo dato PID o nome esatto previa conferma utente."""
            if not self._richiedi_conferma(f"Terminare il processo '{target}'?"):
                return "Operazione annullata dall'utente."
            return tools.termina_processo(target)

        def attiva_modalita_prestazioni() -> str:
            """Attiva il piano Prestazioni Eccellenti e chiude app non protette previa conferma utente."""
            if not self._richiedi_conferma("Attivare la Modalità Prestazioni e chiudere le app non essenziali?"):
                return "Operazione annullata dall'utente."
            return tools.attiva_modalita_prestazioni()

        def pulisci_file_temporanei() -> str:
            """Elimina i file temporanei non in uso da TEMP previa conferma utente."""
            if not self._richiedi_conferma("Eliminare i file temporanei non in uso dalla cartella TEMP?"):
                return "Operazione annullata dall'utente."
            return tools.pulisci_file_temporanei()

        def pulisci_cache_mirata_c() -> str:
            """Pulisce in modo sicuro le cache pesanti su C: (DirectX Shader Cache, NVIDIA DX/GLCache, Temp) previa conferma utente."""
            if not self._richiedi_conferma(
                "Eseguire la pulizia mirata delle cache sicure su C: (DirectX Shader Cache, NVIDIA DX/GLCache, Temp)?"
            ):
                return "Operazione annullata dall'utente."
            return tools.pulisci_cache_mirata_c()["messaggio"]

        def blocca_lhm_da_lan() -> str:
            """Crea una regola Windows Firewall per bloccare la porta 8085 di LHM dalla LAN previa conferma utente."""
            if not self._richiedi_conferma("Creare una regola Windows Firewall (richiederà UAC — User Account Control) per bloccare l'accesso esterno alla porta 8085 di LibreHardwareMonitor?"):
                return "Operazione annullata dall'utente."
            return tools.blocca_lhm_da_lan()

        def esegui_trim_ssd(lettera: str = "C") -> str:
            """Esegue il comando TRIM (ReTrim) su un'unità SSD Windows (es. 'C') previa conferma utente (può richiedere UAC)."""
            lettera_disp = str(lettera or "").strip().rstrip(":\\").upper() or "?"
            if not self._richiedi_conferma(
                f"Eseguire il comando TRIM (ReTrim SSD) sull'unità {lettera_disp}:? (Può richiedere conferma UAC)"
            ):
                return "Operazione annullata dall'utente."
            return tools.esegui_trim_ssd(lettera)

        def attiva_ottimizzazione_rete() -> str:
            """Attiva Net Tuning (No Network Throttling, SystemResponsiveness=0, Nagle OFF, NIC EEE/Power Saving OFF) previa conferma utente (1 UAC)."""
            if not self._richiedi_conferma(
                "Attivare Net Tuning (NetworkThrottlingIndex OFF, Nagle OFF, risparmio energetico/EEE scheda di rete OFF)?\n"
                "Richiederà 1 conferma UAC (User Account Control) ed è completamente reversibile."
            ):
                return "Operazione annullata dall'utente."
            return tools.attiva_ottimizzazione_rete()

        def ripristina_ottimizzazione_rete() -> str:
            """Ripristina le impostazioni di rete Windows predefinite salvate prima del Net Tuning previa conferma utente (1 UAC)."""
            if not self._richiedi_conferma(
                "Ripristinare le impostazioni di rete Windows predefinite (Net Tuning OFF)?\n"
                "Richiederà 1 conferma UAC (User Account Control)."
            ):
                return "Operazione annullata dall'utente."
            return tools.ripristina_ottimizzazione_rete()

        def attiva_win_gaming_tuning(disabilita_mpo: bool = False) -> str:
            """Attiva MMCSS Tasks\\Games (GPU=8, Priority=6, High), CPU Core Parking OFF (100%) e GameDVR OFF previa conferma utente (1 UAC)."""
            extra_mpo = " + MPO OFF (riavvio PC)" if disabilita_mpo else ""
            if not self._richiedi_conferma(
                f"Attivare Win Gaming Tuning (MMCSS Tasks\\Games, CPU Core Parking OFF, GameDVR OFF{extra_mpo})?\n"
                "Richiederà 1 conferma UAC ed è completamente reversibile."
            ):
                return "Operazione annullata dall'utente."
            return tools.attiva_win_gaming_tuning(disabilita_mpo=disabilita_mpo)

        def ripristina_win_gaming_tuning() -> str:
            """Ripristina MMCSS Tasks\\Games, CPU Core Parking, GameDVR e MPO ai valori Windows originali previa conferma utente (1 UAC)."""
            if not self._richiedi_conferma(
                "Ripristinare Win Gaming Tuning (MMCSS Games, CPU Core Parking, GameDVR, MPO) ai default Windows?\n"
                "Richiederà 1 conferma UAC."
            ):
                return "Operazione annullata dall'utente."
            return tools.ripristina_win_gaming_tuning()

        def toggle_mpo_windows(disabilita: bool = True) -> str:
            """Disabilita o riabilita MPO (Multi-Plane Overlay) in HKLM\\Dwm previa conferma utente (1 UAC, richiede riavvio)."""
            azione = "Disabilitare" if disabilita else "Riabilitare"
            if not self._richiedi_conferma(
                f"{azione} MPO (Multi-Plane Overlay) in Windows? Richiederà 1 conferma UAC e un riavvio del PC."
            ):
                return "Operazione annullata dall'utente."
            return tools.toggle_mpo_windows(disabilita=disabilita)

        def attiva_ram_windows_lite(includi_policy_sistema: bool = True) -> str:
            """Attiva RAM & Windows Lite (Widget OFF, App UWP background OFF, Search Highlights OFF, Edge Preload OFF) previa conferma utente."""
            nota_uac = " (richiederà 1 conferma UAC per le Policy HKLM)" if includi_policy_sistema else " (zero UAC)"
            if not self._richiedi_conferma(
                f"Attivare RAM & Windows Lite (Widget OFF, App UWP in background OFF, Search Highlights OFF, Edge Preload OFF)?{nota_uac}"
            ):
                return "Operazione annullata dall'utente."
            return tools.attiva_ram_windows_lite(includi_policy_sistema=includi_policy_sistema)

        def ripristina_ram_windows_lite() -> str:
            """Ripristina Widget, App UWP background, Search Highlights e Policy Edge/Dsh ai valori predefiniti previa conferma utente."""
            if not self._richiedi_conferma(
                "Ripristinare RAM & Windows Lite (Widget, App UWP background, Search Highlights, Edge) ai valori Windows originali?"
            ):
                return "Operazione annullata dall'utente."
            return tools.ripristina_ram_windows_lite()

        def riduci_working_set_background() -> str:
            """Riduce il Working Set RAM (EmptyWorkingSet) dei processi background non protetti senza chiudere app, previa conferma utente."""
            if not self._richiedi_conferma(
                "Ridurre il Working Set RAM dei processi background non protetti per liberare RAM fisica (senza chiudere app)?"
            ):
                return "Operazione annullata dall'utente."
            return tools.riduci_working_set_background()["messaggio"]

        def attiva_game_mode_windows() -> str:
            """Attiva Windows Game Mode e Optimizations for Windowed Games in HKCU (zero UAC, reversibile) previa conferma utente."""
            if not self._richiedi_conferma(
                "Attivare Windows Game Mode (AutoGameModeEnabled=1) e Optimizations for Windowed Games (SwapEffectUpgradeEnable=1)?"
            ):
                return "Operazione annullata dall'utente."
            return tools.attiva_game_mode_windows()

        def ripristina_game_mode_windows() -> str:
            """Ripristina Windows Game Mode e Optimizations for Windowed Games allo stato precedente previa conferma utente."""
            if not self._richiedi_conferma(
                "Ripristinare Windows Game Mode e Optimizations for Windowed Games allo stato originale?"
            ):
                return "Operazione annullata dall'utente."
            return tools.ripristina_game_mode_windows()

        def imposta_componenti_background_mai() -> str:
            """Imposta su 'Mai' in background (HKCU, zero UAC, reversibile) i componenti UWP non essenziali (Phone Link, CrossDevice, Widget, Bing, ecc.) previa conferma utente."""
            if not self._richiedi_conferma(
                "Impostare su 'Mai' le autorizzazioni in background dei componenti non essenziali "
                "(Phone Link, CrossDevice, Widget, Bing, Edge Game Assist, Feedback Hub, ecc.)? Zero UAC e 100% reversibile."
            ):
                return "Operazione annullata dall'utente."
            return tools.imposta_componenti_background_mai()

        def ripristina_componenti_background_uwp() -> str:
            """Ripristina le autorizzazioni in background dei componenti UWP allo stato originale previa conferma utente."""
            if not self._richiedi_conferma(
                "Ripristinare le autorizzazioni in background originali dei componenti UWP modificati?"
            ):
                return "Operazione annullata dall'utente."
            return tools.ripristina_componenti_background_uwp()

        def attiva_defender_scan_tuning(max_cpu_pct: int = 20) -> str:
            """Limita la CPU delle scansioni Windows Defender (10-50%, default 20%) e abilita scansioni solo in idle (1 UAC, protezione sempre attiva) previa conferma utente."""
            if not self._richiedi_conferma(
                f"Ottimizzare le scansioni Windows Defender (CPU max {max_cpu_pct}%, scansioni solo a PC inattivo, protezione in tempo reale sempre attiva)?\n"
                "Richiederà 1 conferma UAC ed è completamente reversibile."
            ):
                return "Operazione annullata dall'utente."
            return tools.attiva_defender_scan_tuning(max_cpu_pct=max_cpu_pct)

        def ripristina_defender_scan_tuning() -> str:
            """Ripristina i parametri di scansione Windows Defender ai valori originali (1 UAC) previa conferma utente."""
            if not self._richiedi_conferma(
                "Ripristinare i parametri di scansione Windows Defender ai valori originali (richiederà 1 conferma UAC)?"
            ):
                return "Operazione annullata dall'utente."
            return tools.ripristina_defender_scan_tuning()

        return [
            tools.analizza_sistema,
            tools.leggi_sensori_cpu,
            tools.monitora_gpu,
            tools.monitora_archiviazione,
            tools.stato_salute_dischi,
            tools.analizza_spazio_disco,
            tools.analizza_cache_pulibili_c,
            tools.info_banchi_ram,
            tools.info_rete_attiva,
            tools.misura_ping,
            tools.diagnostica_latenza_rete,
            tools.analizza_processi_rete,
            tools.stato_ottimizzazioni_gaming,
            tools.stato_ottimizzazione_rete,
            tools.stato_win_gaming_tuning,
            tools.stato_msi_mode_dispositivi,
            tools.stato_ram_windows_lite,
            tools.stato_game_mode_windows,
            tools.stato_componenti_background_uwp,
            tools.stato_defender_scan_tuning,
            tools.info_versioni_sistema,
            tools.piano_energetico_attivo,
            tools.stato_sicurezza_lhm,
            tools.elenca_app_avvio,
            disabilita_app_avvio,
            termina_processo,
            attiva_modalita_prestazioni,
            tools.ripristina_modalita_bilanciata,
            pulisci_file_temporanei,
            pulisci_cache_mirata_c,
            blocca_lhm_da_lan,
            esegui_trim_ssd,
            attiva_ottimizzazione_rete,
            ripristina_ottimizzazione_rete,
            attiva_win_gaming_tuning,
            ripristina_win_gaming_tuning,
            toggle_mpo_windows,
            attiva_ram_windows_lite,
            ripristina_ram_windows_lite,
            riduci_working_set_background,
            attiva_game_mode_windows,
            ripristina_game_mode_windows,
            imposta_componenti_background_mai,
            ripristina_componenti_background_uwp,
            attiva_defender_scan_tuning,
            ripristina_defender_scan_tuning,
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
            "controllare dischi, spazio occupato ed eseguire TRIM sugli SSD, verificare rete, ping, jitter, processi che usano la rete, "
            "stato aggregato gaming (stato_ottimizzazioni_gaming), Net Tuning, Windows Game Mode / Windowed Optimizations e Win Gaming Tuning "
            "(MMCSS Tasks\\Games, CPU Core Parking, GameDVR, MPO, MSI Mode GPU/NIC). "
            "Quando l'utente segnala lag o ping alto, usa diagnostica_latenza_rete, analizza_processi_rete e stato_ottimizzazione_rete; "
            "quando segnala stutter/micro-stutter, usa stato_win_gaming_tuning, stato_game_mode_windows e stato_msi_mode_dispositivi. "
            "Controlla versioni di Windows/driver, gestisci app all'avvio, termina processi bloccati in modo sicuro, attiva la modalità prestazioni, "
            "pulisci file temporanei o ripristina il piano bilanciato. Non chiudere né suggerire mai di "
            "disabilitare i processi protetti configurati (es. Riot Vanguard, Riot Client, Discord, Steam). "
            "Prima di disabilitare un'app all'avvio, terminare un processo, eseguire TRIM, modificare Net Tuning, Game Mode o Win Gaming/MPO, chiedi sempre conferma esplicita all'utente."
        )
        return types.GenerateContentConfig(
            system_instruction=istruzioni,
            tools=self._costruisci_tools(),
            temperature=0.2,
        )

    def _inizializza(self, modello: str, history=None):
        try:
            if self.client is None:
                self.client = genai.Client(http_options=types.HttpOptions(timeout=settings.GEMINI_TIMEOUT_MS))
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
        "503", "504", "429", "404",
        "UNAVAILABLE", "OVERLOADED", "NOT_FOUND",
        "RESOURCE_EXHAUSTED", "DEADLINE_EXCEEDED",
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
            if puo_fallback and any(cod in risultato for cod in self._FALLBACK_ERROR_TOKENS):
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