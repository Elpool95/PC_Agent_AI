# Testing, Quality Gate & Skill — PC Agent AI

## 1. Suite di Test & JUnit XML

La suite di test usa `pytest` + `pytest-cov` configurati in `config/pytest.ini`.

### Comandi principali

```bash
# Installazione dipendenze di sviluppo
pip install -r requirements-dev.txt

# Esecuzione suite completa (JUnit XML + coverage >= 80%)
python -m pytest -c config/pytest.ini --rootdir=.

# Solo test di usabilità GUI
python -m pytest -c config/pytest.ini --rootdir=. tests/test_gui.py -v --no-cov

# Analisi statica di sicurezza (SAST)
bandit -r config modules -ll

# Valutazione automatica delle skill
python .agents/skills/skill-evaluator/scripts/evaluate_skills.py
```

### Struttura dei test (`tests/`)

- `tests/test_tools.py`: test unitari su sensori CPU/ventole/GPU/RAM/dischi/rete, piani energetici, avvio, pulizia temp/cache, TRIM SSD, persistenza atomica `transazione_json`, servizi gaming (`14` servizi incluso `wuauserv`), mascheramento percorsi, sicurezza LHM e test DAST/Pentest su input malevoli.
- `tests/test_ai_agent.py`: prompt dinamico hardware, lazy-init on-demand, `30` tool consolidati, fallback automatico su `503`/`404`, gestione offline e conferma HITL sui tool sensibili.
- `tests/test_gui.py`: test di usabilità e layout Tkinter offscreen (etichette pulsanti, ancoraggio inferiore, colori indipendenti per singolo disco, toggle modalità, `Lock LHM`, `Clear`, `Settings`, azioni locali e loop telemetria).
- `tests/test_installer.py`: test di sicurezza download/estrazione LibreHardwareMonitor (HTTPS/host allowlist, protezione Zip Slip, auto-start e rimozione task duplicati).
- `tests/test_skills_evaluator.py`: verifica automatica di punteggio, struttura, frontmatter YAML e token budget delle skill.
- `tests/test_win_gaming_tuning.py`: test su MMCSS `Tasks\Games`, `powrprof.dll`, Core Parking, GameDVR, MPO, MSI Mode, Game Mode Windows, RAM & Windows Lite, EcoQoS e Win11 Timer Resolution.

### Output

- Report standard JUnit XML generato automaticamente in `reports/junit.xml`.
- Soglia obbligatoria di copertura: **`>= 80%`** su `config` e `modules` (**121 test passati in 13.51s**, **81.40% coverage**).

## 2. Regole di Workspace (`.agents/rules/`)

- `project.md`: mappa dei file, vincoli di portabilità, architettura e convenzioni Git.
- `security.md`: checklist obbligatoria SAST, DAST, Pentest e Hardening.
- `testing.md`: obbligo di creare test per ogni nuovo task/fix, rispettare il Quality Gate `>= 80%` e validare ogni skill creata o modificata.
- `sonar-quality.md`: vincoli su complessità cognitiva (`<= 15`), assenza di letterali duplicati (`>= 3` occorrenze) e refactoring pulito.
- `devops-dependencies.md`: policy di controllo CVE e aggiornamenti sicuri SemVer delle dipendenze.
- `markdown.md`: regole di formattazione Markdown (`MD022`, `MD031`, `MD032`, newline finale).

## 3. Skill di Workspace (`.agents/skills/`)

Tutte le skill includono frontmatter YAML standard, header, criteri di verifica e footer, e vengono validate automaticamente da `skill-evaluator`:

- **`continuous-optimizer`**: audit periodico di performance CPU/RAM/subprocess/streaming AI, tuning Windows e opportunità di modularizzazione.
- **`dependency-upgrade`**: controllo CVE e nuove versioni SemVer su `requirements*.txt` con Quality Gate completo.
- **`docs-sync`**: allineamento della documentazione tecnica con moduli, servizi, skill e metriche di test reali.
- **`skill-evaluator`**: rubric (0–100) e script Python (`scripts/evaluate_skills.py`) per valutare struttura, triggerability, budget token e sicurezza delle skill.
- **`sonar-quality-check`**: verifica qualità del codice, complessità cognitiva, code smell e hotspot stile SonarQube/SonarLint.
- **`test-suite`**: esecuzione SAST (`bandit`), `pytest`, JUnit XML e verifica coverage `>= 80%`.
- **`usability-test`**: verifica automatizzata e checklist UX della GUI Tkinter.
