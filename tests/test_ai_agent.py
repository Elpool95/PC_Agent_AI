from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from modules.ai_agent import GeminiAgent


def _patch_hw_and_client(mock_client):
    return (
        patch("modules.ai_agent.genai.Client", return_value=mock_client),
        patch("modules.tools.info_cpu_nome", return_value="Test CPU"),
        patch("modules.tools.monitora_gpu", return_value={"gpu": "Test GPU"}),
        patch("modules.tools.info_versioni_sistema", return_value={"windows": "Windows 11 Test", "driver_gpu": "555.00"}),
    )


def test_gemini_agent_init_and_dynamic_prompt():
    mock_client = MagicMock()
    mock_chat = MagicMock()
    mock_chat.send_message.return_value = SimpleNamespace(text="Risposta OK")
    mock_chat.send_message_stream.return_value = [SimpleNamespace(text="Ciao "), SimpleNamespace(text="Mondo")]
    mock_client.chats.create.return_value = mock_chat

    p1, p2, p3, p4 = _patch_hw_and_client(mock_client)
    with p1, p2, p3, p4:
        ag = GeminiAgent(hw_info={"windows": "Windows 11 Cached"})
        assert ag.errore_init is None
        assert "Test CPU" in ag._config_chat.system_instruction
        assert "Test GPU" in ag._config_chat.system_instruction
        assert "Windows 11 Cached" in ag._config_chat.system_instruction
        assert ag.invia("ciao") == "Risposta OK"

        chunks = []
        assert ag.invia_stream("ciao stream", on_chunk=chunks.append) == "Ciao Mondo"
        assert chunks == ["Ciao ", "Mondo"]


def test_gemini_agent_fallback_on_503_and_404():
    mock_client = MagicMock()
    chat_fail_503 = MagicMock()
    chat_fail_503.send_message.side_effect = RuntimeError("503 UNAVAILABLE")
    chat_fail_503.get_history.return_value = ["prev"]

    chat_fail_404 = MagicMock()
    chat_fail_404.send_message.side_effect = RuntimeError("404 NOT_FOUND")
    chat_fail_404.get_history.return_value = ["prev"]

    chat_ok = MagicMock()
    chat_ok.send_message.return_value = SimpleNamespace(text="Risposta dal fallback")

    mock_client.chats.create.side_effect = [chat_fail_503, chat_fail_404, chat_ok]
    stati = []

    p1, p2, p3, p4 = _patch_hw_and_client(mock_client)
    with p1, p2, p3, p4:
        ag = GeminiAgent()
        risposta = ag.invia("test fallback", on_retry=stati.append)

    assert risposta == "Risposta dal fallback"
    assert len(stati) == 2
    assert ag.modello_corrente == "gemini-3.5-flash-lite"


def test_gemini_agent_non_retryable_error():
    mock_client = MagicMock()
    mock_chat = MagicMock()
    mock_chat.send_message.side_effect = ValueError("Bad request")
    mock_client.chats.create.return_value = mock_chat

    p1, p2, p3, p4 = _patch_hw_and_client(mock_client)
    with p1, p2, p3, p4:
        ag = GeminiAgent()
        res = ag.invia("ciao")
    assert res.startswith("Errore:")


def test_gemini_agent_offline_init_error():
    with patch("modules.ai_agent.genai.Client", side_effect=RuntimeError("No API Key")):
        ag = GeminiAgent()
        assert ag.errore_init == "No API Key"
        res = ag.invia("ciao")
        assert "non disponibile" in res.lower()


def test_gemini_agent_hitl_confirmation_blocks_and_allows():
    mock_client = MagicMock()
    mock_client.chats.create.return_value = MagicMock()

    p1, p2, p3, p4 = _patch_hw_and_client(mock_client)
    with p1, p2, p3, p4:
        ag_deny = GeminiAgent(confirm_callback=lambda msg: False)
        tools_map = {getattr(fn, "__name__", ""): fn for fn in ag_deny._config_chat.tools}

        patch_names = [
            "termina_processo", "disabilita_app_avvio", "ripristina_app_avvio", "attiva_modalita_prestazioni",
            "pulisci_file_temporanei", "pulisci_cache_mirata_c", "pulisci_storage_avanzato", "pulisci_winsxs_dism",
            "blocca_lhm_da_lan",
            "esegui_trim_ssd", "attiva_ottimizzazione_rete", "ripristina_ottimizzazione_rete",
            "attiva_win_gaming_tuning", "ripristina_win_gaming_tuning", "toggle_mpo_windows",
            "attiva_ram_windows_lite", "ripristina_ram_windows_lite", "riduci_working_set_background",
            "pulisci_standby_list_ram", "imposta_memory_compression",
            "imposta_componenti_background_mai", "ripristina_componenti_background_uwp",
            "attiva_defender_scan_tuning", "ripristina_defender_scan_tuning",
            "aggiungi_esclusione_defender", "rimuovi_esclusione_defender",
            "disabilita_porte_inutilizzate", "ripristina_porte_inutilizzate",
            "crea_punto_ripristino", "imposta_dns_rapido", "attiva_msi_mode_dispositivi",
            "ripristina_msi_mode_dispositivi", "esegui_fix_sistema",
            "pulisci_driver_vecchi_gpu", "imposta_blocco_driver_wu",
            "ottimizza_disco",
        ]
        with ExitStack() as stack:
            mocks = {n: stack.enter_context(patch(f"modules.tools.{n}")) for n in patch_names}
            m_net_st = stack.enter_context(patch("modules.tools.stato_ottimizzazione_rete", return_value={"attivo": True}))
            m_ports_scan = stack.enter_context(patch("modules.tools.scansiona_porte_inutilizzate", return_value={"ok": True, "sicuri_attivi": []}))
            m_disk_ana = stack.enter_context(patch("modules.tools.analizza_ottimizzazione_disco", return_value={"ok": True, "unita": "D"}))
            assert "diagnostica_latenza_rete" in tools_map
            assert "analizza_processi_rete" in tools_map
            assert "gestisci_rete_gaming" in tools_map
            assert "gestisci_porte_inutilizzate" in tools_map
            assert "ottimizza_disco" in tools_map
            assert tools_map["gestisci_rete_gaming"]("stato") == {"attivo": True}
            assert tools_map["gestisci_porte_inutilizzate"]("scansiona") == {"ok": True, "sicuri_attivi": []}
            assert tools_map["ottimizza_disco"]("D", "analizza") == {"ok": True, "unita": "D"}
            m_net_st.assert_called_once()
            m_ports_scan.assert_called_once()
            m_disk_ana.assert_called_once_with("D")
            assert "annullata" in tools_map["termina_processo"]("notepad.exe").lower()
            assert "annullata" in tools_map["disabilita_app_avvio"]("SomeApp").lower()
            assert "annullata" in tools_map["ripristina_app_avvio"]("SomeApp").lower()
            assert "annullata" in tools_map["attiva_modalita_prestazioni"]().lower()
            assert "annullata" in tools_map["gestisci_cache_e_temp"]("pulisci_temp").lower()
            assert "annullata" in tools_map["gestisci_cache_e_temp"]("pulisci_cache_c").lower()
            assert "annullata" in tools_map["gestisci_cache_e_temp"]("pulisci_avanzato", chiavi=["pip_cache"]).lower()
            assert "annullata" in tools_map["gestisci_cache_e_temp"]("pulisci_winsxs").lower()
            assert "annullata" in tools_map["gestisci_punto_ripristino"]("crea", "Test RP").lower()
            assert "annullata" in tools_map["blocca_lhm_da_lan"]().lower()
            assert "annullata" in tools_map["esegui_trim_ssd"]("C").lower()
            assert "annullata" in tools_map["gestisci_rete_gaming"]("attiva").lower()
            assert "annullata" in tools_map["gestisci_rete_gaming"]("ripristina").lower()
            assert "annullata" in tools_map["gestisci_rete_gaming"]("imposta_dns", dns_preset="cloudflare").lower()
            assert "annullata" in tools_map["gestisci_win_gaming_tuning"]("attiva").lower()
            assert "annullata" in tools_map["gestisci_win_gaming_tuning"]("ripristina").lower()
            assert "annullata" in tools_map["gestisci_win_gaming_tuning"]("mpo_off").lower()
            assert "annullata" in tools_map["gestisci_win_gaming_tuning"]("msi_attiva", msi_target="gpu").lower()
            assert "annullata" in tools_map["gestisci_win_gaming_tuning"]("msi_ripristina").lower()
            assert "annullata" in tools_map["esegui_fix_sistema"]("sfc").lower()
            assert "annullata" in tools_map["gestisci_driver_gpu"]("pulisci").lower()
            assert "annullata" in tools_map["gestisci_driver_gpu"]("blocca_wu").lower()
            assert "annullata" in tools_map["gestisci_driver_gpu"]("sblocca_wu").lower()
            assert "annullata" in tools_map["gestisci_ram_windows_lite"]("attiva").lower()
            assert "annullata" in tools_map["gestisci_ram_windows_lite"]("ripristina").lower()
            assert "annullata" in tools_map["gestisci_ram_windows_lite"]("working_set").lower()
            assert "annullata" in tools_map["gestisci_ram_windows_lite"]("pulisci_standby").lower()
            assert "annullata" in tools_map["gestisci_ram_windows_lite"]("compressione_off").lower()
            assert "annullata" in tools_map["gestisci_componenti_background_uwp"]("disattiva").lower()
            assert "annullata" in tools_map["gestisci_componenti_background_uwp"]("ripristina").lower()
            assert "annullata" in tools_map["gestisci_defender_scan_tuning"]("attiva").lower()
            assert "annullata" in tools_map["gestisci_defender_scan_tuning"]("ripristina").lower()
            assert "annullata" in tools_map["gestisci_defender_scan_tuning"]("aggiungi_esclusione", percorso="D:\\Games").lower()
            assert "annullata" in tools_map["gestisci_defender_scan_tuning"]("rimuovi_esclusione", percorso="D:\\Games").lower()
            assert "annullata" in tools_map["gestisci_porte_inutilizzate"]("disabilita").lower()
            assert "annullata" in tools_map["gestisci_porte_inutilizzate"]("ripristina").lower()
            assert "annullata" in tools_map["ottimizza_disco"]("D", "defrag").lower()
            for m in mocks.values():
                m.assert_not_called()

        allow_returns = {
            "termina_processo": "OK_KILL",
            "disabilita_app_avvio": "OK_DIS",
            "ripristina_app_avvio": "OK_REST_APP",
            "attiva_modalita_prestazioni": "OK_PERF",
            "pulisci_file_temporanei": "OK_TEMP",
            "pulisci_cache_mirata_c": {"messaggio": "OK_CACHE_C"},
            "analizza_cache_pulibili_c": {"totale_mb": 12.0},
            "analizza_storage_avanzato": {"totale_mb": 42.0},
            "pulisci_storage_avanzato": {"messaggio": "OK_ADV_CLEAN"},
            "pulisci_winsxs_dism": {"messaggio": "OK_WINSXS"},
            "audit_driver_e_hardware": {"ok": True, "avvisi": []},
            "elenca_punti_ripristino": {"ok": True, "punti": []},
            "crea_punto_ripristino": {"messaggio": "OK_RP_NEW"},
            "blocca_lhm_da_lan": "OK_LHM",
            "esegui_trim_ssd": "OK_TRIM",
            "attiva_ottimizzazione_rete": "OK_NET_ON",
            "ripristina_ottimizzazione_rete": "OK_NET_OFF",
            "stato_dns_attivo": {"ok": True, "dns": ["1.1.1.1"]},
            "svuota_cache_dns": "OK_FLUSH_DNS",
            "imposta_dns_rapido": "OK_DNS_CF",
            "attiva_win_gaming_tuning": "OK_WG_ON",
            "toggle_mpo_windows": "OK_MPO",
            "attiva_msi_mode_dispositivi": "OK_MSI_ON",
            "ripristina_msi_mode_dispositivi": "OK_MSI_OFF",
            "esegui_fix_sistema": {"messaggio": "OK_FIX_SFC"},
            "riduci_working_set_background": {"messaggio": "OK_WS"},
            "leggi_memoria_standby": {"standby_mb": 1000, "free_mb": 8000},
            "pulisci_standby_list_ram": {"messaggio": "OK_SB"},
            "stato_memory_compression": {"attiva": True, "ram_totale_gb": 24.0},
            "imposta_memory_compression": "OK_COMP_OFF",
            "attiva_defender_scan_tuning": "OK_DEF",
            "stato_esclusioni_defender": {"esclusioni_attive": ["D:\\Games"]},
            "aggiungi_esclusione_defender": "OK_DEF_ADD",
            "rimuovi_esclusione_defender": "OK_DEF_REM",
            "disabilita_porte_inutilizzate": "OK_PORTS_DIS",
            "ripristina_porte_inutilizzate": "OK_PORTS_RES",
            "ottimizza_disco": "OK_OPT_D",
        }
        with ExitStack() as stack_allow:
            m_allow = {
                name: stack_allow.enter_context(patch(f"modules.tools.{name}", return_value=val))
                for name, val in allow_returns.items()
            }
            ag_allow = GeminiAgent(confirm_callback=lambda msg: True)
            tools_allow = {getattr(fn, "__name__", ""): fn for fn in ag_allow._config_chat.tools}
            assert tools_allow["termina_processo"]("notepad.exe") == "OK_KILL"
            assert tools_allow["disabilita_app_avvio"]("SomeApp") == "OK_DIS"
            assert tools_allow["ripristina_app_avvio"]("SomeApp") == "OK_REST_APP"
            assert tools_allow["attiva_modalita_prestazioni"]() == "OK_PERF"
            assert tools_allow["gestisci_cache_e_temp"]("analizza") == {"totale_mb": 12.0}
            assert tools_allow["gestisci_cache_e_temp"]("analizza_avanzato") == {"totale_mb": 42.0}
            assert tools_allow["gestisci_cache_e_temp"]("pulisci_temp") == "OK_TEMP"
            assert tools_allow["gestisci_cache_e_temp"]("pulisci_cache_c") == "OK_CACHE_C"
            assert tools_allow["gestisci_cache_e_temp"]("pulisci_avanzato", chiavi=["pip_cache"], includi_winsxs=True) == "OK_ADV_CLEAN"
            assert tools_allow["gestisci_cache_e_temp"]("pulisci_winsxs") == "OK_WINSXS"
            assert tools_allow["audit_driver_e_hardware"]() == {"ok": True, "avvisi": []}
            assert tools_allow["gestisci_punto_ripristino"]("lista") == {"ok": True, "punti": []}
            assert tools_allow["gestisci_punto_ripristino"]("crea", "Check RP") == "OK_RP_NEW"
            assert tools_allow["blocca_lhm_da_lan"]() == "OK_LHM"
            assert tools_allow["esegui_trim_ssd"]("C") == "OK_TRIM"
            assert tools_allow["gestisci_rete_gaming"]("attiva") == "OK_NET_ON"
            assert tools_allow["gestisci_rete_gaming"]("ripristina") == "OK_NET_OFF"
            assert tools_allow["gestisci_rete_gaming"]("stato_dns") == {"ok": True, "dns": ["1.1.1.1"]}
            assert tools_allow["gestisci_rete_gaming"]("flush_dns") == "OK_FLUSH_DNS"
            assert tools_allow["gestisci_rete_gaming"]("imposta_dns", dns_preset="cloudflare") == "OK_DNS_CF"
            assert tools_allow["gestisci_win_gaming_tuning"]("attiva", disabilita_mpo=True) == "OK_WG_ON"
            assert tools_allow["gestisci_win_gaming_tuning"]("mpo_off") == "OK_MPO"
            assert tools_allow["gestisci_win_gaming_tuning"]("msi_attiva", msi_target="gpu") == "OK_MSI_ON"
            assert tools_allow["gestisci_win_gaming_tuning"]("msi_ripristina") == "OK_MSI_OFF"
            assert tools_allow["esegui_fix_sistema"]("sfc") == "OK_FIX_SFC"
            assert tools_allow["gestisci_ram_windows_lite"]("working_set") == "OK_WS"
            assert tools_allow["gestisci_ram_windows_lite"]("stato_standby") == {"standby_mb": 1000, "free_mb": 8000}
            assert tools_allow["gestisci_ram_windows_lite"]("pulisci_standby") == "OK_SB"
            assert tools_allow["gestisci_ram_windows_lite"]("stato_compressione") == {"attiva": True, "ram_totale_gb": 24.0}
            assert tools_allow["gestisci_ram_windows_lite"]("compressione_off") == "OK_COMP_OFF"
            assert tools_allow["gestisci_defender_scan_tuning"]("attiva", max_cpu_pct=25) == "OK_DEF"
            assert tools_allow["gestisci_defender_scan_tuning"]("lista_esclusioni") == {"esclusioni_attive": ["D:\\Games"]}
            assert tools_allow["gestisci_defender_scan_tuning"]("aggiungi_esclusione", percorso="D:\\Games") == "OK_DEF_ADD"
            assert tools_allow["gestisci_defender_scan_tuning"]("rimuovi_esclusione", percorso="D:\\Games") == "OK_DEF_REM"
            assert tools_allow["gestisci_porte_inutilizzate"]("disabilita", includi_opzionali=True) == "OK_PORTS_DIS"
            assert tools_allow["gestisci_porte_inutilizzate"]("ripristina") == "OK_PORTS_RES"
            assert tools_allow["ottimizza_disco"]("D", "defrag") == "OK_OPT_D"
            m_allow["termina_processo"].assert_called_once_with("notepad.exe")
            m_allow["disabilita_app_avvio"].assert_called_once_with("SomeApp", tipo="auto")
            m_allow["ripristina_app_avvio"].assert_called_once_with("SomeApp")
            m_allow["attiva_modalita_prestazioni"].assert_called_once()
            m_allow["analizza_cache_pulibili_c"].assert_called_once()
            m_allow["analizza_storage_avanzato"].assert_called_once()
            m_allow["pulisci_file_temporanei"].assert_called_once()
            m_allow["pulisci_cache_mirata_c"].assert_called_once()
            m_allow["pulisci_storage_avanzato"].assert_called_once_with(chiavi=["pip_cache"], includi_winsxs=True)
            m_allow["pulisci_winsxs_dism"].assert_called_once()
            m_allow["audit_driver_e_hardware"].assert_called_once()
            m_allow["elenca_punti_ripristino"].assert_called_once()
            m_allow["crea_punto_ripristino"].assert_called_once_with("Check RP")
            m_allow["blocca_lhm_da_lan"].assert_called_once()
            m_allow["esegui_trim_ssd"].assert_called_once_with("C")
            m_allow["attiva_ottimizzazione_rete"].assert_called_once()
            m_allow["ripristina_ottimizzazione_rete"].assert_called_once()
            m_allow["stato_dns_attivo"].assert_called_once()
            m_allow["svuota_cache_dns"].assert_called_once()
            m_allow["imposta_dns_rapido"].assert_called_once_with(preset="cloudflare")
            m_allow["attiva_win_gaming_tuning"].assert_called_once_with(disabilita_mpo=True)
            m_allow["toggle_mpo_windows"].assert_called_once_with(disabilita=True)
            m_allow["attiva_msi_mode_dispositivi"].assert_called_once_with(target="gpu")
            m_allow["ripristina_msi_mode_dispositivi"].assert_called_once()
            m_allow["esegui_fix_sistema"].assert_called_once_with(azione="sfc")
            m_allow["riduci_working_set_background"].assert_called_once()
            m_allow["leggi_memoria_standby"].assert_called_once()
            m_allow["pulisci_standby_list_ram"].assert_called_once_with(consenti_uac=True)
            m_allow["stato_memory_compression"].assert_called_once()
            m_allow["imposta_memory_compression"].assert_called_once_with(abilita=False)
            m_allow["attiva_defender_scan_tuning"].assert_called_once_with(max_cpu_pct=25)
            m_allow["stato_esclusioni_defender"].assert_called_once()
            m_allow["aggiungi_esclusione_defender"].assert_called_once_with("D:\\Games")
            m_allow["rimuovi_esclusione_defender"].assert_called_once_with("D:\\Games")
            m_allow["disabilita_porte_inutilizzate"].assert_called_once_with(includi_opzionali=True)
            m_allow["ripristina_porte_inutilizzate"].assert_called_once()
            m_allow["ottimizza_disco"].assert_called_once_with(lettera="D", modalita="defrag")


def test_gemini_agent_stream_fallback_e_nuovi_tool():
    mock_client = MagicMock()
    chat_quota = MagicMock()
    chat_quota.send_message_stream.side_effect = RuntimeError("429 RESOURCE_EXHAUSTED")
    chat_quota.get_history.return_value = []

    chat_timeout = MagicMock()
    chat_timeout.send_message_stream.side_effect = RuntimeError("504 DEADLINE_EXCEEDED")
    chat_timeout.get_history.return_value = []

    chat_ok = MagicMock()
    chat_ok.send_message_stream.return_value = [SimpleNamespace(text="Stream "), SimpleNamespace(text="OK")]

    mock_client.chats.create.side_effect = [chat_quota, chat_timeout, chat_ok]
    retries = []
    chunks = []

    p1, p2, p3, p4 = _patch_hw_and_client(mock_client)
    with p1, p2, p3, p4:
        ag = GeminiAgent(confirm_callback=lambda msg: True)
        out = ag.invia_stream("test", on_chunk=chunks.append, on_retry=retries.append)
        assert out == "Stream OK"
        assert chunks == ["Stream ", "OK"]
        assert len(retries) == 2

        # Verifica nuovi tool consolidati e wrapper HITL Game Mode
        tools_map = {getattr(fn, "__name__", ""): fn for fn in ag._config_chat.tools}
        assert len(ag._config_chat.tools) == 40
        assert "stato_ottimizzazioni_gaming" in tools_map
        assert "gestisci_game_mode_windows" in tools_map
        assert "gestisci_app_winget" in tools_map
        assert "tool_leggi_errori_windows" in tools_map
        assert "tool_diagnostica_sospensione_schermo" in tools_map
        with patch("modules.tools.stato_game_mode_windows", return_value={"attivo": False}) as m_gm_st, \
             patch("modules.tools.attiva_game_mode_windows", return_value="GM_ON") as m_gm_on, \
             patch("modules.tools.ripristina_game_mode_windows", return_value="GM_OFF") as m_gm_off:
            assert tools_map["gestisci_game_mode_windows"]("stato") == {"attivo": False}
            assert tools_map["gestisci_game_mode_windows"]("attiva") == "GM_ON"
            assert tools_map["gestisci_game_mode_windows"]("ripristina") == "GM_OFF"
            m_gm_st.assert_called_once()
            m_gm_on.assert_called_once()
            m_gm_off.assert_called_once()

        # Se lo streaming fallisce dopo aver ricevuto chunk parziali, restituisce il testo parziale
        def _partial_stream(_txt):
            yield SimpleNamespace(text="Parziale")
            raise RuntimeError("503 UNAVAILABLE")

        chat_ok.send_message_stream.side_effect = _partial_stream
        assert ag.invia_stream("test parziale") == "Parziale"

    # Negazione HITL su Game Mode
    with p1, p2, p3, p4:
        ag_no = GeminiAgent(confirm_callback=lambda msg: False)
        t_no = {getattr(fn, "__name__", ""): fn for fn in ag_no._config_chat.tools}
        with patch("modules.tools.attiva_game_mode_windows") as m_no1, \
             patch("modules.tools.ripristina_game_mode_windows") as m_no2:
            assert "annullata" in t_no["gestisci_game_mode_windows"]("attiva").lower()
            assert "annullata" in t_no["gestisci_game_mode_windows"]("ripristina").lower()
            m_no1.assert_not_called()
            m_no2.assert_not_called()


def test_gemini_agent_lazy_defers_init_even_with_api_key(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "fake-api-key-123456")
    with patch("modules.ai_agent.GeminiAgent._inizializza") as m_init:
        ag = GeminiAgent(lazy=True)
        m_init.assert_not_called()
        assert ag.chat is None

    mock_client = MagicMock()
    mock_chat = MagicMock()
    mock_chat.send_message.return_value = SimpleNamespace(text="Lazy OK")
    mock_client.chats.create.return_value = mock_chat
    p1, p2, p3, p4 = _patch_hw_and_client(mock_client)
    with p1, p2, p3, p4:
        ag_real = GeminiAgent(lazy=True)
        assert ag_real.chat is None
        assert ag_real.invia("ciao") == "Lazy OK"
        assert ag_real.chat is not None


def test_gemini_agent_fallback_on_read_timeout():
    from config import settings
    from modules import ai_agent

    mock_client = MagicMock()
    chat_timeout = MagicMock()
    chat_timeout.send_message_stream.side_effect = TimeoutError("The read operation timed out")
    chat_timeout.get_history.return_value = []

    chat_ok = MagicMock()
    chat_ok.send_message_stream.return_value = [SimpleNamespace(text="Fallback timeout OK")]

    mock_client.chats.create.side_effect = [chat_timeout, chat_ok]
    retries = []

    p1, p2, p3, p4 = _patch_hw_and_client(mock_client)
    with p1 as m_client, p2, p3, p4:
        ag = GeminiAgent()
        out = ag.invia_stream("test timeout", on_retry=retries.append)

    assert out == "Fallback timeout OK"
    assert len(retries) == 1
    assert ag.modello_corrente == settings.GEMINI_FALLBACK_MODELS[0]
    http_opts = m_client.call_args.kwargs.get("http_options")
    assert http_opts is not None
    assert http_opts.timeout == settings.GEMINI_TIMEOUT_MS
    if getattr(ai_agent.types, "HttpRetryOptions", None) is not None:
        assert http_opts.retry_options.attempts == 1


def test_gemini_agent_thinking_config_e_ntfs_modes():
    from modules import ai_agent

    mock_client = MagicMock()
    p1, p2, p3, p4 = _patch_hw_and_client(mock_client)
    with p1, p2, p3, p4:
        ag = GeminiAgent(confirm_callback=lambda msg: True)
        if getattr(ai_agent.types, "ThinkingConfig", None) is not None:
            assert ag._config_chat.thinking_config is not None
            lvl = ag._config_chat.thinking_config.thinking_level
            assert str(getattr(lvl, "value", lvl)).upper() == "LOW"

            # Verifica auto-rimozione thinking_config su 400 INVALID_ARGUMENT legato al thinking
            chat_bad = MagicMock()
            chat_bad.send_message_stream.side_effect = RuntimeError(
                "400 INVALID_ARGUMENT. Thinking level LOW is not supported for this model."
            )
            chat_bad.get_history.return_value = []
            chat_good = MagicMock()
            chat_good.send_message_stream.return_value = [SimpleNamespace(text="Self-healed OK")]
            mock_client.chats.create.side_effect = [chat_bad, chat_good]
            ag2 = GeminiAgent(confirm_callback=lambda msg: True)
            assert ag2.invia_stream("ciao") == "Self-healed OK"
            assert ag2._config_chat.thinking_config is None

        tools_map = {getattr(fn, "__name__", ""): fn for fn in ag._config_chat.tools}
        with patch("modules.tools.stato_ntfs_tuning", return_value={"attivo": False}) as m_st, \
             patch("modules.tools.attiva_ntfs_tuning", return_value="NTFS ON") as m_on, \
             patch("modules.tools.ripristina_ntfs_tuning", return_value="NTFS OFF") as m_off:
            assert tools_map["ottimizza_disco"](modalita="ntfs_stato") == {"attivo": False}
            assert tools_map["ottimizza_disco"](modalita="ntfs_attiva") == "NTFS ON"
            assert tools_map["ottimizza_disco"](modalita="ntfs_ripristina") == "NTFS OFF"
            m_st.assert_called_once()
            m_on.assert_called_once()
            m_off.assert_called_once()




