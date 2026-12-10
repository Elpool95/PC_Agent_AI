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
            "termina_processo", "disabilita_app_avvio", "attiva_modalita_prestazioni",
            "pulisci_file_temporanei", "pulisci_cache_mirata_c", "blocca_lhm_da_lan",
            "esegui_trim_ssd", "attiva_ottimizzazione_rete", "ripristina_ottimizzazione_rete",
            "attiva_win_gaming_tuning", "ripristina_win_gaming_tuning", "toggle_mpo_windows",
            "attiva_ram_windows_lite", "ripristina_ram_windows_lite", "riduci_working_set_background",
            "imposta_componenti_background_mai", "ripristina_componenti_background_uwp",
            "attiva_defender_scan_tuning", "ripristina_defender_scan_tuning",
            "disabilita_porte_inutilizzate", "ripristina_porte_inutilizzate",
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
            assert "annullata" in tools_map["attiva_modalita_prestazioni"]().lower()
            assert "annullata" in tools_map["gestisci_cache_e_temp"]("pulisci_temp").lower()
            assert "annullata" in tools_map["gestisci_cache_e_temp"]("pulisci_cache_c").lower()
            assert "annullata" in tools_map["blocca_lhm_da_lan"]().lower()
            assert "annullata" in tools_map["esegui_trim_ssd"]("C").lower()
            assert "annullata" in tools_map["gestisci_rete_gaming"]("attiva").lower()
            assert "annullata" in tools_map["gestisci_rete_gaming"]("ripristina").lower()
            assert "annullata" in tools_map["gestisci_win_gaming_tuning"]("attiva").lower()
            assert "annullata" in tools_map["gestisci_win_gaming_tuning"]("ripristina").lower()
            assert "annullata" in tools_map["gestisci_win_gaming_tuning"]("mpo_off").lower()
            assert "annullata" in tools_map["gestisci_ram_windows_lite"]("attiva").lower()
            assert "annullata" in tools_map["gestisci_ram_windows_lite"]("ripristina").lower()
            assert "annullata" in tools_map["gestisci_ram_windows_lite"]("working_set").lower()
            assert "annullata" in tools_map["gestisci_componenti_background_uwp"]("disattiva").lower()
            assert "annullata" in tools_map["gestisci_componenti_background_uwp"]("ripristina").lower()
            assert "annullata" in tools_map["gestisci_defender_scan_tuning"]("attiva").lower()
            assert "annullata" in tools_map["gestisci_defender_scan_tuning"]("ripristina").lower()
            assert "annullata" in tools_map["gestisci_porte_inutilizzate"]("disabilita").lower()
            assert "annullata" in tools_map["gestisci_porte_inutilizzate"]("ripristina").lower()
            assert "annullata" in tools_map["ottimizza_disco"]("D", "defrag").lower()
            for m in mocks.values():
                m.assert_not_called()

        ag_allow = GeminiAgent(confirm_callback=lambda msg: True)
        tools_allow = {getattr(fn, "__name__", ""): fn for fn in ag_allow._config_chat.tools}
        with patch("modules.tools.termina_processo", return_value="OK_KILL") as m_kill2, \
             patch("modules.tools.disabilita_app_avvio", return_value="OK_DIS") as m_dis2, \
             patch("modules.tools.attiva_modalita_prestazioni", return_value="OK_PERF") as m_perf2, \
             patch("modules.tools.pulisci_file_temporanei", return_value="OK_TEMP") as m_temp2, \
             patch("modules.tools.pulisci_cache_mirata_c", return_value={"messaggio": "OK_CACHE_C"}) as m_cache_c2, \
             patch("modules.tools.analizza_cache_pulibili_c", return_value={"totale_mb": 12.0}) as m_cache_an2, \
             patch("modules.tools.blocca_lhm_da_lan", return_value="OK_LHM") as m_lhm2, \
             patch("modules.tools.esegui_trim_ssd", return_value="OK_TRIM") as m_trim2, \
             patch("modules.tools.attiva_ottimizzazione_rete", return_value="OK_NET_ON") as m_net_on2, \
             patch("modules.tools.ripristina_ottimizzazione_rete", return_value="OK_NET_OFF") as m_net_off2, \
             patch("modules.tools.attiva_win_gaming_tuning", return_value="OK_WG_ON") as m_wg_on2, \
             patch("modules.tools.toggle_mpo_windows", return_value="OK_MPO") as m_mpo2, \
             patch("modules.tools.riduci_working_set_background", return_value={"messaggio": "OK_WS"}) as m_ws2, \
             patch("modules.tools.attiva_defender_scan_tuning", return_value="OK_DEF") as m_def2, \
             patch("modules.tools.disabilita_porte_inutilizzate", return_value="OK_PORTS_DIS") as m_pdis2, \
             patch("modules.tools.ripristina_porte_inutilizzate", return_value="OK_PORTS_RES") as m_pres2, \
             patch("modules.tools.ottimizza_disco", return_value="OK_OPT_D") as m_optd2:
            assert tools_allow["termina_processo"]("notepad.exe") == "OK_KILL"
            assert tools_allow["disabilita_app_avvio"]("SomeApp") == "OK_DIS"
            assert tools_allow["attiva_modalita_prestazioni"]() == "OK_PERF"
            assert tools_allow["gestisci_cache_e_temp"]("analizza") == {"totale_mb": 12.0}
            assert tools_allow["gestisci_cache_e_temp"]("pulisci_temp") == "OK_TEMP"
            assert tools_allow["gestisci_cache_e_temp"]("pulisci_cache_c") == "OK_CACHE_C"
            assert tools_allow["blocca_lhm_da_lan"]() == "OK_LHM"
            assert tools_allow["esegui_trim_ssd"]("C") == "OK_TRIM"
            assert tools_allow["gestisci_rete_gaming"]("attiva") == "OK_NET_ON"
            assert tools_allow["gestisci_rete_gaming"]("ripristina") == "OK_NET_OFF"
            assert tools_allow["gestisci_win_gaming_tuning"]("attiva", disabilita_mpo=True) == "OK_WG_ON"
            assert tools_allow["gestisci_win_gaming_tuning"]("mpo_off") == "OK_MPO"
            assert tools_allow["gestisci_ram_windows_lite"]("working_set") == "OK_WS"
            assert tools_allow["gestisci_defender_scan_tuning"]("attiva", max_cpu_pct=25) == "OK_DEF"
            assert tools_allow["gestisci_porte_inutilizzate"]("disabilita", includi_opzionali=True) == "OK_PORTS_DIS"
            assert tools_allow["gestisci_porte_inutilizzate"]("ripristina") == "OK_PORTS_RES"
            assert tools_allow["ottimizza_disco"]("D", "defrag") == "OK_OPT_D"
            m_kill2.assert_called_once_with("notepad.exe")
            m_dis2.assert_called_once_with("SomeApp")
            m_perf2.assert_called_once()
            m_cache_an2.assert_called_once()
            m_temp2.assert_called_once()
            m_cache_c2.assert_called_once()
            m_lhm2.assert_called_once()
            m_trim2.assert_called_once_with("C")
            m_net_on2.assert_called_once()
            m_net_off2.assert_called_once()
            m_wg_on2.assert_called_once_with(disabilita_mpo=True)
            m_mpo2.assert_called_once_with(disabilita=True)
            m_ws2.assert_called_once()
            m_def2.assert_called_once_with(max_cpu_pct=25)
            m_pdis2.assert_called_once_with(includi_opzionali=True)
            m_pres2.assert_called_once()
            m_optd2.assert_called_once_with(lettera="D", modalita="defrag")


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
        assert len(ag._config_chat.tools) == 32
        assert "stato_ottimizzazioni_gaming" in tools_map
        assert "gestisci_game_mode_windows" in tools_map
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



