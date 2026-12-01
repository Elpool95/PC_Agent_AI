# SonarQube Code Quality & Clean Code Rules

Ogni volta che si aggiunge una feature, si modifica un modulo Python o si corregge un bug in `config/` o `modules/`, rispettare queste regole prima di chiudere il task per evitare nuove issue SonarQube / SonarLint.

## 1. Regole di scrittura preventive (Python / Sonar)

- **Complessità cognitiva (`python:S3776`)**: mantenere la complessità cognitiva di ogni funzione **`<= 15`**; estrarre helper mirati quando aumentano annidamenti, `if/elif` multipli o loop innestati.
- **Duplicazione letterali (`python:S1192`)**: non ripetere la stessa stringa letterale (>= 5 caratteri) 3 o più volte nello stesso file; definirla come costante di modulo.
- **Eccezioni specifiche (`python:S5754`, `python:S1186`)**: evitare `except:` nudi e preferire eccezioni mirate (`OSError`, `ValueError`, `subprocess.SubprocessError`) evitando blocchi vuoti non motivati.
- **Codice pulito (`python:S1481`, `python:S1172`, `python:S1128`)**: nessun import, variabile locale o parametro inutilizzato (usare `_nome` solo per callback/eventi richiesti dalla firma).
- **Security Hotspots (`S2076`, `S4721`, `S1313`)**: mai `shell=True`, validare sempre input verso `subprocess`/registro con regex o allowlist, evitare IP hardcoded non necessari (annotare con `# nosec` solo falsi positivi verificati).
- **Nessuna duplicazione di codice**: evitare blocchi copia-incolla tra funzioni o test; fattorizzare helper condivisi.

## 2. Verifica obbligatoria a fine feature

1. Se il plugin **SonarQube** è installato/attivo, eseguire `sonar-analyze` sui file modificati e risolvere tutte le issue **Blocker / Critical / High** (e i nuovi Code Smell rilevanti) prima di chiudere il task.
2. Eseguire sempre il Quality Gate locale: `py_compile`, `bandit -r modules config -ll` (0 issue Medium/High) e `pytest -c config/pytest.ini --rootdir=.` (0 errori, coverage `>= 80%`).
