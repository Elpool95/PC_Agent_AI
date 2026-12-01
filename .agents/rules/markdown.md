# Regole Markdown — PC Agent AI

Ogni volta che crei o modifichi file `.md` (`README.md`, `doc/*.md`, `CONTRIBUTING.md`, `SECURITY.md`, `.agents/rules/*.md`, `.agents/skills/*/SKILL.md`), rispetta rigorosamente le regole di `markdownlint` configurate in `.markdownlint.json`:

## Formattazione obbligatoria

- **MD022 (righe vuote intorno ai titoli)**: inserisci sempre una riga vuota prima e dopo ogni intestazione (`#`, `##`, `###`, ecc.), tranne alla riga 1 del file.
- **MD032 (righe vuote intorno agli elenchi)**: inserisci sempre una riga vuota prima e dopo ogni lista puntata o numerata (non attaccare mai un elenco direttamente sotto un titolo o un paragrafo).
- **MD031 (righe vuote intorno ai blocchi di codice)**: inserisci sempre una riga vuota prima e dopo ogni blocco fenced (` ``` `).
- **MD040 (linguaggio sui blocchi di codice)**: specifica sempre il linguaggio sui blocchi fenced (es. `bash`, `python`, `powershell`, `json`, `text`).
- **MD012 / MD009 / MD047**: niente righe vuote consecutive multiple, niente spazi finali superflui, termina sempre il file con una singola newline finale (`\n`).
- **MD026**: non chiudere i titoli con punteggiatura finale (`.`, `:`, `!`, `?`).
- **MD033 / MD041**: evita HTML inline salvo gli elementi esplicitamente consentiti in `.markdownlint.json` (`p`, `img`, `br`, `details`, `summary`).
