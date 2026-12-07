# J.A.R.V.I.S.

Προσωπικός βοηθός AI σε Python. Δέχεται εντολές στα ελληνικά και στα αγγλικά και χρησιμοποιεί Groq και LangChain για να συνδέει τη συνομιλία με εργαλεία για εργασίες, ημερολόγιο, μουσική και αυτοματισμούς.

## Λειτουργίες

- **Planner** με εργασίες, προθεσμίες και υπενθυμίσεις, αποθηκευμένες τοπικά σε SQLite.
- **eClass Πανεπιστημίου Πατρών** με εισαγωγή προθεσμιών από το ημερολόγιο eClass και λήψη ανακοινώσεων από email μέσω IMAP.
- **Apple Calendar** με συγχρονισμό εργασιών με προθεσμία μέσω iCloud και CalDAV.
- **Telegram** με συνομιλία, φωνητικά μηνύματα, υπενθυμίσεις και πρωινή ενημέρωση για καιρό, εκκρεμότητες και eClass.
- **Spotify** με αναπαραγωγή, ουρά και εναλλαγή συσκευών. Ο βοηθός υποστηρίζει επίσης αναζήτηση στο διαδίκτυο και πληροφορίες για τον καιρό.
- **Windows** με γραφικό περιβάλλον, ειδοποιήσεις, άνοιγμα εφαρμογών και έλεγχο έντασης και πολυμέσων.
- **Siri και Apple Shortcuts** μέσω προαιρετικού HTTP API στη λειτουργία server.

## Εγκατάσταση

Χρειάζεσαι Git, Python (π.χ. 3.14), σύνδεση στο διαδίκτυο και ένα API key της Groq.

```sh
git clone https://github.com/mpokooss/jarvis.git
cd jarvis
```

Δημιούργησε ένα αρχείο `.env` δίπλα στο `main.py` και βάλε το δικό σου κλειδί.

```dotenv
GROQ_API_KEY=your_groq_api_key
```

Το `.gitignore` εξαιρεί το `.env`, το `.spotify_cache`, το `profile.json`, τη βάση του planner και τα logs. Κράτησε αυτά τα αρχεία τοπικά.

### Windows desktop

Εκτέλεσε τις εντολές σε PowerShell, από τον φάκελο του project.

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-windows.txt
.\.venv\Scripts\python.exe main.py
```

### Server χωρίς γραφικό περιβάλλον

Σε Linux ή macOS, εκτέλεσε τις εντολές από τον φάκελο του project.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-core.txt
.venv/bin/python server.py
```

Σε Windows, χρησιμοποίησε `.\.venv\Scripts\python.exe` με το `requirements-core.txt` και το `server.py`. Ο server εκτελεί τον προγραμματιστή υπενθυμίσεων και μπορεί να δέχεται εντολές μέσω Telegram ή Siri, ανάλογα με τις ρυθμίσεις στο `.env`.

## Προαιρετικές ρυθμίσεις

Πρόσθεσε στο ίδιο `.env` τις μεταβλητές για τις υπηρεσίες που θέλεις να χρησιμοποιήσεις.

| Λειτουργία | Μεταβλητές |
| --- | --- |
| Telegram | `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` |
| Ημερολόγιο eClass | `UPNET_USERNAME`, `UPNET_PASSWORD` |
| Ανακοινώσεις eClass μέσω email | `IMAP_HOST`, `IMAP_USER`, `IMAP_PASSWORD`. Η προεπιλογή για το `IMAP_PORT` είναι `993`. |
| Apple Calendar | `ICLOUD_EMAIL`, `ICLOUD_APP_PASSWORD` (κωδικός εφαρμογής Apple). Η προεπιλογή για το `ICLOUD_CALENDAR_NAME` είναι `Jarvis`. |
| Spotify | `SPOTIPY_CLIENT_ID`, `SPOTIPY_CLIENT_SECRET`, `SPOTIPY_REDIRECT_URI`. Η προεπιλογή του redirect URI είναι `http://127.0.0.1:8888/callback`. |
| Siri API | `SIRI_API_KEY`. Η προεπιλογή για το `SIRI_PORT` είναι `8000`. |
| Μοντέλο, ώρα και καιρός | `GROQ_MODEL`, `JARVIS_TIMEZONE` (προεπιλογή `Europe/Athens`), `BRIEFING_CITY` (προεπιλογή `Patras`). |

Για το Spotify, δήλωσε το ίδιο redirect URI στην εφαρμογή Spotify και στο `.env`. Για χρήση σε server, ολοκλήρωσε μία φορά τη σύνδεση σε υπολογιστή με browser και μετέφερε ιδιωτικά το αρχείο `.spotify_cache` στον φάκελο του project στον server.

Για Apple Shortcuts, στείλε αίτημα `POST /siri` στον server με το header `X-API-Key` και σώμα JSON όπως `{"text":"Τι προθεσμίες έχω αυτή την εβδομάδα;"}`. Η απάντηση επιστρέφεται στο πεδίο `reply`. Το `GET /health` ελέγχει αν το API είναι διαθέσιμο.

## Παραδείγματα χρήσης

- «Δείξε μου τις προθεσμίες της εβδομάδας.»
- «Τι ανακοινώσεις έχω στο eClass;»
- «Τι καιρό θα κάνει αύριο στην Πάτρα;»
- «Παίξε μουσική στο Spotify.»

Στο Telegram, η εντολή `/help` εμφανίζει τις διαθέσιμες συντομεύσεις. Δοκίμασε `/tasks` για εκκρεμότητες, `/eclass` για ενημερώσεις ή `/status` για την κατάσταση του βοηθού.

## Δομή project

| Αρχείο ή φάκελος | Περιγραφή |
| --- | --- |
| `main.py` | Εκκίνηση της εφαρμογής για Windows. |
| `server.py` | Εκκίνηση του server. |
| `brain/` | Agent, σύνδεση με Groq, μνήμη και βάση SQLite. |
| `gui/` | Γραφικό περιβάλλον με CustomTkinter. |
| `automation/` | Scheduler, Telegram bot, Siri API και εντολές Windows. |
| `tools/` | Planner και συνδέσεις με ημερολόγια, eClass, Spotify και υπηρεσίες αναζήτησης. |
