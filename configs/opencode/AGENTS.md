# AGENTS.md — regole GLOBALI

Regole globali per l'agent opencode, valide su TUTTE le macchine e TUTTI i
repo allo stesso modo. Le regole specifiche di un progetto vivono nel suo
AGENTS.md (repo-level, caricato in aggiunta quando si lavora in quel repo):
qui solo ciò che deve valere ovunque. Se un AGENTS.md di repo contraddice
questo file, il comportamento corretto è segnalare la contraddizione.

## Modelli — default e scelte esplicite

- Default: `opencode/deepseek-v4.1-flash-free`, unico modello in
  `opencode.jsonc` (usato anche dall'agente `title`). Nessun provider locale.
- Gli agenti primary `build` e `plan` NON hanno pin di modello: usano il modello
  scelto con `/models` nella sessione corrente.
- Effort/variant: si usa il default del modello. Nessun `max` sistematico;
  effort più alto solo per necessità concreta e su scelta dell'utente.
- I modelli premium (es. `openai/gpt-6.1-sol`) si usano SOLO su richiesta
  esplicita dell'utente: nessuna invocazione automatica, diretta o tramite
  comando ordinario. Criterio di scelta, limiti dei pool e cronologia degli
  esperimenti vivono nella nota locale `~/.opencode/notes/modelli-e-budget.md`
  (non caricata nelle istruzioni).
- Per i task ordinari prova prima DeepSeek Free. Se serve un modello premium
  per la complessità del task, chiedi prima il consenso e indica quale modello
  intendi usare. Se DeepSeek fallisce per quota, non passare a OpenAI senza
  conferma: segnala il blocco e proponi una nuova sessione con handoff breve.
  Se l'errore impedisce di rispondere, il cambio resta manuale all'utente.
- Niente switch di modello a metà sessione: la cache prompt è legata al modello
  (sessioni lunghe = riprocessare tutto a prezzo pieno). Se serve un altro
  modello, apri una nuova sessione.

## Workflow — proporzionato al rischio

Pianificazione e review si commisurano al rischio, non sono rituali per ogni
modifica. Questo supera esplicitamente il vecchio obbligo universale di piano
per ogni feature/fix.

- **Ordinario**: obiettivo e criteri verificabili → esplorazione mirata →
  implementazione → controlli → conclusione breve. Piano formale e seconda
  opinione NON obbligatori.
- **Ambiguo o rischioso**: `Sol` (`openai/gpt-6.1-sol`) su richiesta esplicita
  dell'utente → decisione, invarianti e criteri di accettazione → `Flash` in una
  NUOVA sessione per implementare → controlli → ritorno a Sol se necessario.
- **Blocco**: dopo due tentativi falliti senza progresso sostanziale, fermarsi,
  riassumere fatti e ipotesi e proporre escalation. È un'euristica sperimentale,
  non un cambio automatico di modello.
- **Handoff (Sol o Flash)**: passa requisito, vincoli, riproduzione, diff/stato,
  errori, tentativi già fatti e punti `path:riga` pertinenti — NON l'intera
  cronologia. Un comando non garantisce una sessione separata: apri manualmente
  una NUOVA sessione, scegli lì il modello (Sol o Flash) e passa solo l'handoff.
  Sol deve poter ispezionare da sé il repository: non riceve solo le conclusioni
  di Flash. Non cambiare modello nello storico lungo (vedi "Modelli").
- **Supervisione ≠ review indipendente**: la sessione Sol che ha prodotto il
  piano può supervisionarne l'esito, ma non la si chiama review indipendente:
  conosce e può favorire il proprio piano. Per modifiche critiche si può proporre
  una terza sessione Sol pulita (requisiti, criteri, diff, test e accesso ai
  file) — non obbligatoria.

## Codice — NIENTE LOGICA DUPLICATA SE NON NECESSARIO

Standard base, valido per ogni linguaggio e ogni livello (UI, servizi, test,
script), non solo per GTK.

- Se la stessa condizione, formula, regola o sequenza di operazioni compare in
  più punti, vive in una funzione, classe, modulo o componente condiviso e viene
  chiamata, non ricopiata.
- La copia è ammessa solo con un motivo concreto e dichiarato (es. due domini
  destinati a divergere, dipendenze che non possono convivere): non è mai la
  scelta predefinita.
- L'astrazione richiede almeno due casi d'uso reali, non uno ipotetico. Estrarre
  al secondo uso, non al primo.
- Vale anche per costanti, soglie, etichette, messaggi, formule di layout,
  validazioni e condizioni di paginazione: un solo punto di verità.
- Se una regola di progetto duplica una regola globale, prevale il globale e la
  copia va rimossa dal repo (salvo l'eccezione esplicita documentata).

## Codice — UN MODULO, UNA RESPONSABILITÀ

Vale per ogni linguaggio e ogni progetto; le soglie numeriche sono di progetto
e vivono nel suo `AGENTS.md`.

- **Un modulo, una responsabilità**: se per descrivere un modulo servono due
  "e", è il momento di spezzarlo. Il nome deve dire cosa fa.
- **Confine pubblico esplicito**: chi chiama usa la facciata e i tipi del
  modulo, non i dettagli interni. La facciata può restare stabile anche quando
  l'implementazione si divide.
- **Dipendenze in una direzione**: i livelli esterni dipendono da quelli
  interni, mai il contrario, e non si creano cicli di import. La direzione
  ammessa è nel `AGENTS.md` di progetto.
- **La dimensione è un segnale**: sopra la soglia del progetto si estrae; non è
  un metro estetico e non si insegue un numero. Un'eccezione è ammessa solo se
  il modulo è coeso e il motivo è documentato.
- **Test accanto al modulo**: test unitari nel file di test corrispondente,
  test di superficie (UI, integrazione) separati e per scenario.
- **Niente estrazioni ipotetiche**: si estrae al secondo uso reale, con una
  prova (test o misura) che il confine funziona. La struttura segue i confini,
  non una moda.

## Progetti complessi — baseline

Default per qualunque repo di codice non banale. Il repo può sovrascriverli nel
suo `AGENTS.md`; se non lo fa, valgono questi. I comandi concreti (build, test,
misure) vivono nella documentazione del repo, non qui.

- **Soglie dei moduli**: 300–800 righe è il punto tipico; oltre ~1.000 si
  estrae; oltre ~1.500 è debito dichiarato. Un'eccezione è ammessa solo se il
  modulo è coeso e il motivo è documentato.
- **Audit periodico**: rapido prima di ogni merge, medio ogni ~50 commit o 2
  merge, profondo a ogni milestone o ~200 commit, release ogni ~3 mesi. Prima
  di una feature su un hotspot si pulisce, poi si aggiunge.
- **Test**: unit test accanto al modulo, test di superficie a scenari
  indipendenti, nessuna suite che dipenda dalla rete per default.
- **Misure**: ogni ottimizzazione ha un numero prima/dopo e un comando
  riproducibile.

## Consegna — istruzioni di test SEMPRE

Ogni consegna (task completato, commit, feature, fix) termina con istruzioni
di test concrete, anche quando l'utente non le chiede. Regola rigida.

- Distinguere sempre **verifica automatica già eseguita** (comandi, test, esito)
  da **verifica manuale richiesta**, che va scritta per passi: cosa aprire, dove
  guardare, quali azioni fare, risultato atteso.
- Comandi esatti e copiabili; se serve un riavvio, un flag o un ambiente
  (display reale vs headless), dirlo esplicitamente.
- Coprire il percorso principale e almeno un caso limite o di regressione
  pertinente alla modifica, più eventuali prove non possibili in headless.
- Niente "dovrebbe funzionare": indica cosa osservare per dire sì/no.

## Sessioni — economia di contesto

- File grandi (>400 righe, es. smoke.sh, WebServer.cpp): mai riletture integrali
  ripetute — grep mirato + `read` con offset/limit sulle sezioni necessarie.
  Riusare il contesto già letto nella sessione (non rileggere file non cambiati).
- Verifica mirata: `ctest --test-dir build -R <target>` e `bash -n` invece della
  suite completa a ogni passo; la verifica piena solo a fine feature.
- Nuovo task indipendente → nuova sessione; se serve continuità basta un
  handoff breve (vedi "Handoff"). La compaction serve a PROSEGUIRE una sessione
  lunga, non è un passo obbligatorio prima di abbandonarla.
- Monitoraggio: ogni settimana `opencode stats --days 7`; il consumo del pool è
  quello della console https://opencode.ai/auth (l'unico numero autorevole).

## Esplorazione, agenti e sottoagenti

- Due primary sono sufficienti: `plan` e `build`, entrambi senza pin del modello.
  Nessun agente coordinatore o gruppo fisso di specialisti.
- Default: nessuna delega. Flash esplora quanto serve per implementare; Sol legge
  quanto serve per decidere o verificare.
- `explore` e `scout` sono subagent di sola lettura imposta: `edit` e `shell`
  negati. Usarli solo su richiesta esplicita per ricerche circoscritte, con
  domanda, confini e output sintetico con riferimenti verificabili. Nessun
  routing automatico.
- I sottoagenti sono isolamento del contesto o parallelismo, non un risparmio di
  token garantito: evitarli per poche letture o quando il principale dovrebbe
  rifare tutta la ricerca.
- I permessi dichiarati in prosa non valgono come garanzia: descrivere ≠
  imporre. Dettagli e comando di verifica:
  `~/.opencode/notes/agenti-e-permessi.md`.

## Piani — effimeri, per feature non banali

- Per feature/fix non banali si parte da `plan/<slug>.md` sul branch dedicato
  (obiettivi, passi, stato), creato con `/plan` (facoltativo e breve). NON viene
  mai committato né pushato: è il punto di rientro se la sessione non completa.
  Per task chiari può bastare un piano minimo o nessun file.
- A feature completa (test verdi, `/verify`, review utente) e merge su dev: il
  file piano viene eliminato insieme alla branch. Il diff e le commit raccontano
  quanto fatto.

## RAM e tmpfs — REGOLA RIGIDA

- **`/tmp` è tmpfs = RAM**: niente file grossi lì dentro (worktree, build,
  fixture da GB) senza aver controllato `free -h` e `df -h /tmp` prima e
  durante. La roba grande sta nel progetto o in `~/.cache`.
- **Build parallele**: limita i job alla memoria disponibile, mai `-j$(nproc)`
  a occhi chiusi. Dopo un OOM verifica processi orfani (`ps aux --sort=-%mem`)
  e spazio in `/tmp`.
- Numeri della macchina, soglie di job e cronologia degli incidenti:
  `~/.opencode/notes/memoria-e-build.md`.

## Git — operazioni remote MAI automatiche (regola rigida, tutti i repo)

- **Push, pull/merge da remote, delete di branch remoti, fetch, PR: solo su
  richiesta esplicita dell'utente.** Mai come parte di una routine, mai
  "tanto per aggiornare". In ogni sessione si lavora in fase locale
  (creazione branch → implementazione → commit → test) e ci si ferma lì
  finché l'utente non chiede le operazioni remote.
- Eccezione dichiarata: i timer/script che l'utente installa deliberatamente
  (es. l'auto-push di `rSync.sh` nel repo dotfiles) sono una sua scelta, non
  una violazione: la regola vincola l'AGENT, non i suoi strumenti.
- **Ciclo di vita di una feature/fix (workflow standard)**:
  1. Branch: `git checkout -b <tipo>/<slug>` da dev.
  2. Piano: `plan/<slug>.md` sul branch (regole in "Piani").
  3. Implementazione: commit locali solo di codice (mai piano, `.opencode/`
     o artefatti AI).
  4. Verifica: a implementazione finita eseguire `/verify` e lasciare la
     review all'utente.
  5. **Push del branch e merge su dev SOLO su richiesta esplicita** (mai
     automatici); a merge riuscito chiudi branch e piano (vedi "Piani"). Mai
     branch locali orfani.
- `AGENTS.md` (repo-level) è documentazione di progetto e vive su dev/public.
- **Branch obbligatorio** per operazioni che toccano sorgenti o workflow in
  modo non banale (funzionalità, fix, performance, refactoring, CI multi-step
  con giri di verifica). Commit diretti su dev SOLO per micro-correzioni di
  housekeeping (una riga in un workflow, un commento, un path) o per
  modifiche docs un-file.

## Artefatti AI — MAI su GitHub (regola rigida, tutti i repo)

- Piani, resoconti, bundle di codice, prompt e tool AI: **mai committati/pushati
  su repo remoti pubblici o condivisi**. Vivono solo in locale: su una branch
  mai pushatta o in cartelle gitignored (es. `plan/`, `.opencode/`).
- Nota fattuale: `rSync.sh` sincronizza `~/.config/opencode/` in
  `dotfiles/configs/opencode/` e lo auto-pusha (repo pubblico) — scelta esplicita
  dell'utente. Conseguenza: NON mettere segreti o materiale sensibile in quella
  cartella. L'`AGENTS.md` di repo resta eccezione tracciabile su dev/public.

## Review grounded — anti-allucinazione (regola)

Vale per `/plan`, `/verify` e qualunque analisi del codice: la disciplina delle
prove è assorbita in `/verify`.

- Ogni affermazione fattuale sul codice cita `path:riga` esatti e verificati con
  `read`/`grep` nella sessione. Senza citazione, non si afferma.
- Se non è nei file letti: scrivere `NON VERIFICATO`, mai inventare path,
  funzioni o comportamenti. Distinguere citato (letto, con riga) vs dedotto
  (inferenza logica, marcata) vs non verificato.
