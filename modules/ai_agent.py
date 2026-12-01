# Copyright (c) 2026 Elpool95
# SPDX-License-Identifier: MIT

import psutil
import time
from google import genai
from google.genai import types
import config.settings as settings
from modules import tools

class GeminiAgent:
    def __init__(self, confirm_callback=None):
        self.client = None
        self.chat = None
        self.errore_init = None
        self.modello_corrente = settings.GEMINI_MODEL
        self.confirm_callback = confirm_callback
        self._config_chat = None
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
            tools.stato_ottimizzazione_rete,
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
        ]

    def _costruisci_config(self):
        cpu_nome = tools.info_cpu_nome()
        cpu_core = psutil.cpu_count(logical=False) or psutil.cpu_count() or "?"
        ram_gb = round(psutil.virtual_memory().total / (1024**3))
        gpu_info = tools.monitora_gpu()
        gpu_nome = gpu_info.get("gpu", "GPU non rilevata")
        win_ver = tools.info_versioni_sistema().get("windows", "Windows")

        istruzioni = (
            f"Sei un Agent AI di ottimizzazione per {win_ver} su un PC con {cpu_nome} ({cpu_core} core), "
            f"{ram_gb} GB di RAM e {gpu_nome}. Rispondi in italiano in modo conciso e pratico. "
            "Usa gli strumenti disponibili per analizzare CPU/RAM/banchi RAM/ventole, monitorare la GPU, "
            "controllare dischi, spazio occupato ed eseguire TRIM sugli SSD, verificare rete, ping, jitter, processi che usano la rete "
            "e stato Net Tuning (quando l'utente segnala lag o ping alto, usa diagnostica_latenza_rete, analizza_processi_rete e stato_ottimizzazione_rete "
            "per individuare la causa e proporre attiva_ottimizzazione_rete o la chiusura di processi non protetti), controllare versioni di Windows/driver, "
            "gestire app all'avvio, terminare processi bloccati in modo sicuro, attivare la modalità prestazioni, "
            "pulire file temporanei o ripristinare il piano bilanciato. Non chiudere né suggerire mai di "
            "disabilitare i processi protetti configurati (es. Riot Vanguard, Riot Client, Discord, Steam). "
            "Prima di disabilitare un'app all'avvio, terminare un processo, eseguire TRIM su un SSD o modificare il Net Tuning, chiedi sempre conferma esplicita all'utente."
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

    def invia(self, testo: str, on_retry=None) -> str:
        if self.chat is None:
            self._inizializza(self.modello_corrente)
            if self.chat is None:
                return f"Agent AI non disponibile (controlla connessione o API key): {self.errore_init}"

        ordine_modelli = [self.modello_corrente] + [
            m for m in [settings.GEMINI_MODEL, *settings.GEMINI_FALLBACK_MODELS] if m != self.modello_corrente
        ]

        ultimo_errore = ""
        for idx, modello in enumerate(ordine_modelli):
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

            try:
                risposta = self.chat.send_message(testo)
                return risposta.text or "Nessuna risposta testuale ricevuta."
            except Exception as e:
                err_str = str(e)
                ultimo_errore = err_str
                da_fallback = any(cod in err_str for cod in ("503", "504", "429", "404", "UNAVAILABLE", "OVERLOADED", "NOT_FOUND"))
                if da_fallback:
                    continue
                return f"Errore: {e}"

        return f"Tutti i modelli Gemini risultano temporaneamente occupati. Ultimo errore: {ultimo_errore}"