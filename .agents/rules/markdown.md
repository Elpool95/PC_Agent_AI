# Regole Markdown — PC Agent AI

Ogni volta che crei o modifichi file `.md` (`README.md`, `doc/*.md`, `CONTRIBUTING.md`, `SECURITY.md`, `.agents/rules/*.md`, `.agents/skills/*/SKILL.md`), rispetta rigorosamente le regole di `markdownlint` configurate in `.markdownlint.json`:

## Formattazione obbligatoria

- **MD001 (gerarchia titoli)**: incrementa i livelli dei titoli di uno per volta senza salti (es. dopo `##` usa `###`, mai `####`).
- **MD009 / MD010 (spazi e tab)**: niente spazi finali superflui e niente tabulazioni (`\t`); usa sempre spazi.
- **MD012 / MD047 (righe vuote e fine file)**: al massimo **1** riga vuota consecutiva (`maximum: 1`) e termina sempre ogni file con **una singola newline finale (`\n`)**, evitando righe vuote prima di EOF.
- **MD022 (righe vuote intorno ai titoli)**: inserisci sempre una riga vuota prima e dopo ogni intestazione (`#`, `##`, `###`, ecc.), tranne alla riga 1 del file o subito dopo il frontmatter YAML.
- **MD024 / MD025 (unicità titoli)**: usa un solo `#` H1 per file ed evita titoli duplicati allo stesso livello gerarchico (`siblings_only: true`).
- **MD026 (punteggiatura nei titoli)**: non chiudere i titoli con punteggiatura finale (`.`, `:`, `!`, `?`).
- **MD029 (liste ordinate)**: mantieni numerazione coerente nelle liste ordinate (`1.`, `2.`, `3.`).
- **MD031 (righe vuote intorno ai blocchi di codice)**: inserisci sempre una riga vuota prima e dopo ogni blocco fenced (` ``` `).
- **MD032 (righe vuote intorno agli elenchi)**: inserisci sempre una riga vuota prima e dopo ogni lista puntata o numerata (non attaccare mai un elenco direttamente sotto un titolo o un paragrafo).
- **MD033 / MD041 (HTML inline)**: evita tag HTML inline salvo gli elementi consentiti in `.markdownlint.json` (`p`, `img`, `br`, `details`, `summary`).
- **MD034 (niente URL nudi)**: scrivi ogni URL come link Markdown `[testo](https://...)`, autolink `<https://...>` oppure in backtick.
- **MD036 (niente grassetto al posto dei titoli)**: non usare **testo in grassetto** su riga isolata per simulare una sezione; usa un'intestazione `#`/`##`/`###`.
- **MD040 (linguaggio sui blocchi di codice)**: specifica sempre il linguaggio sui blocchi fenced (es. `bash`, `python`, `powershell`, `json`, `text`).
- **MD058 (righe vuote intorno alle tabelle)**: inserisci sempre una riga vuota prima e dopo ogni tabella Markdown.

## Verifica rapida post-modifica

Dopo ogni modifica a file `.md`, verifica assenza di righe vuote doppie, blocchi senza linguaggio o senza righe vuote adiacenti e newline singola a EOF (`MD012`, `MD022`, `MD031`, `MD032`, `MD047`, `MD058`).
