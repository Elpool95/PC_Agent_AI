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

        with patch("modules.tools.termina_processo") as m_kill, \
             patch("modules.tools.disabilita_app_avvio") as m_dis, \
             patch("modules.tools.attiva_modalita_prestazioni") as m_perf, \
             patch("modules.tools.pulisci_file_temporanei") as m_temp, \
             patch("modules.tools.blocca_lhm_da_lan") as m_lhm, \
             patch("modules.tools.esegui_trim_ssd") as m_trim, \
             patch("modules.tools.attiva_ottimizzazione_rete") as m_net_on, \
             patch("modules.tools.ripristina_ottimizzazione_rete") as m_net_off:
            assert "diagnostica_latenza_rete" in tools_map
            assert "analizza_processi_rete" in tools_map
            assert "stato_ottimizzazione_rete" in tools_map
            assert "annullata" in tools_map["termina_processo"]("notepad.exe").lower()
            assert "annullata" in tools_map["disabilita_app_avvio"]("SomeApp").lower()
            assert "annullata" in tools_map["attiva_modalita_prestazioni"]().lower()
            assert "annullata" in tools_map["pulisci_file_temporanei"]().lower()
            assert "annullata" in tools_map["blocca_lhm_da_lan"]().lower()
            assert "annullata" in tools_map["esegui_trim_ssd"]("C").lower()
            assert "annullata" in tools_map["attiva_ottimizzazione_rete"]().lower()
            assert "annullata" in tools_map["ripristina_ottimizzazione_rete"]().lower()
            m_kill.assert_not_called()
            m_dis.assert_not_called()
            m_perf.assert_not_called()
            m_temp.assert_not_called()
            m_lhm.assert_not_called()
            m_trim.assert_not_called()
            m_net_on.assert_not_called()
            m_net_off.assert_not_called()

        ag_allow = GeminiAgent(confirm_callback=lambda msg: True)
        tools_allow = {getattr(fn, "__name__", ""): fn for fn in ag_allow._config_chat.tools}
        with patch("modules.tools.termina_processo", return_value="OK_KILL") as m_kill2, \
             patch("modules.tools.disabilita_app_avvio", return_value="OK_DIS") as m_dis2, \
             patch("modules.tools.attiva_modalita_prestazioni", return_value="OK_PERF") as m_perf2, \
             patch("modules.tools.pulisci_file_temporanei", return_value="OK_TEMP") as m_temp2, \
             patch("modules.tools.blocca_lhm_da_lan", return_value="OK_LHM") as m_lhm2, \
             patch("modules.tools.esegui_trim_ssd", return_value="OK_TRIM") as m_trim2, \
             patch("modules.tools.attiva_ottimizzazione_rete", return_value="OK_NET_ON") as m_net_on2, \
             patch("modules.tools.ripristina_ottimizzazione_rete", return_value="OK_NET_OFF") as m_net_off2:
            assert tools_allow["termina_processo"]("notepad.exe") == "OK_KILL"
            assert tools_allow["disabilita_app_avvio"]("SomeApp") == "OK_DIS"
            assert tools_allow["attiva_modalita_prestazioni"]() == "OK_PERF"
            assert tools_allow["pulisci_file_temporanei"]() == "OK_TEMP"
            assert tools_allow["blocca_lhm_da_lan"]() == "OK_LHM"
            assert tools_allow["esegui_trim_ssd"]("C") == "OK_TRIM"
            assert tools_allow["attiva_ottimizzazione_rete"]() == "OK_NET_ON"
            assert tools_allow["ripristina_ottimizzazione_rete"]() == "OK_NET_OFF"
            m_kill2.assert_called_once_with("notepad.exe")
            m_dis2.assert_called_once_with("SomeApp")
            m_perf2.assert_called_once()
            m_temp2.assert_called_once()
            m_lhm2.assert_called_once()
            m_trim2.assert_called_once_with("C")
            m_net_on2.assert_called_once()
            m_net_off2.assert_called_once()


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

        # Verifica nuovi tool registrati e wrapper HITL Game Mode
        tools_map = {getattr(fn, "__name__", ""): fn for fn in ag._config_chat.tools}
        assert "stato_ottimizzazioni_gaming" in tools_map
        assert "stato_game_mode_windows" in tools_map
        with patch("modules.tools.attiva_game_mode_windows", return_value="GM_ON") as m_gm_on, \
             patch("modules.tools.ripristina_game_mode_windows", return_value="GM_OFF") as m_gm_off:
            assert tools_map["attiva_game_mode_windows"]() == "GM_ON"
            assert tools_map["ripristina_game_mode_windows"]() == "GM_OFF"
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
            assert "annullata" in t_no["attiva_game_mode_windows"]().lower()
            assert "annullata" in t_no["ripristina_game_mode_windows"]().lower()
            m_no1.assert_not_called()
            m_no2.assert_not_called()


def test_gemini_agent_lazy_without_api_key(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with patch("modules.ai_agent.GeminiAgent._inizializza") as m_init:
        ag = GeminiAgent(lazy=True)
        m_init.assert_not_called()
        assert ag.chat is None


