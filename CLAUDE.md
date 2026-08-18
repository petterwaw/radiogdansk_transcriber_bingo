# CLAUDE.md - kontekst projektu

## Cel
Bot do lokalnej transkrypcji strumienia Radia Gdańsk, żeby złapać 3 hasła
konkursowe emitowane na antenie w ciągu dnia, bez konieczności ręcznego
słuchania radia cały dzień. Wynik ma być zweryfikowalny ręcznie (nie ufamy
w 100% automatycznej ekstrakcji - transkrypcja mowy i LLM mogą się mylić).

## Kontekst konkursu (z regulaminu - `regulamin-wakacyjne-bingo.pdf`)
Konkurs: **"Wakacyjne Bingo Radia Gdańsk"**, organizator: Radio Gdańsk S.A.
Trwa 8 lipca - 30 sierpnia 2026, pon-pt.

- Każdego dnia stacja emituje **3 hasła-słowa** opisujące jedno miejsce/
  aktywność na Pomorzu, każde w innym oknie czasowym:
  - 1. hasło: **07:00-08:00**
  - 2. hasło: **10:00-11:00**
  - 3. hasło: **12:00-13:00**
- Prowadzący zapowiada hasło formułą typu: *"Dzisiejsze hasło to..."*,
  *"Dzisiejsze pierwsze słowo bingo to..."* itp.
- Czasem to samo hasło pada więcej niż raz w danym oknie - trzeba to
  odróżnić od sytuacji, gdy padają dwa RÓŻNE słowa (błąd transkrypcji albo
  coś nietypowego) - to drugie wymaga ręcznej weryfikacji przez usera.
- Zgłoszenia (SMS / WhatsApp tekst / WhatsApp głosowe) trzeba wysłać PO
  emisji wszystkich trzech haseł, w godzinach 7:00-16:00. Bot nie wysyła
  zgłoszeń - tylko pomaga złapać same hasła, zgłoszenie robi user ręcznie.
- Nagroda: karta paliwowa 500 zł/dzień, zwycięzcę wybiera prowadzący
  spośród poprawnych odpowiedzi z najciekawszym uzasadnieniem.

## Architektura rozwiązania
Świadoma decyzja: **transkrypcja i wywołania LLM są rozdzielone**, żeby nie
marnować tokenów/kosztów API.

1. **Transkrypcja (faster-whisper, lokalnie, CPU)** - działa CIĄGLE od
   startu skryptu, niezależnie od okien konkursowych. Nagrywanie strumienia
   przez `ffmpeg` (segmentacja na kawałki WAV co `CHUNK_SECONDS`, domyślnie
   30s), każdy kawałek transkrybowany i dopisywany do `transkrypcja.txt`
   z numerem linii (`#0007 [timestamp] tekst`).

2. **Ekstrakcja hasła (LLM - Claude, opcjonalnie OpenAI)** - NIE sprawdza
   każdego fragmentu na bieżąco. Zamiast tego, dla każdego z 3 okien:
   - `CHECK_DELAY_MINUTES` (domyślnie 1 min) po końcu okna -> "główne
     sprawdzenie": wysyła CAŁĄ zebraną w tym oknie transkrypcję naraz,
     prosi LLM o wyodrębnienie hasła + numery linii źródłowych + notatkę o
     ew. rozbieżnościach między powtórzeniami.
   - jeśli nic nie znaleziono -> opcjonalny fallback pod koniec
     `BUFFER_MINUTES` (domyślnie 10 min) na wypadek spóźnionej audycji.
   - W normalnym dniu: **3 zapytania do API**, w najgorszym razie 6.

3. Wynik trafia do `hasla_wykryte.csv` z odniesieniem do numerów linii w
   `transkrypcja.txt`, żeby user mógł ręcznie zweryfikować każde trafienie.

## Struktura plików
- `radio_transcriber.py` - główny skrypt (cała logika opisana wyżej)
- `requirements.txt` - `faster-whisper`, `anthropic` (opcjonalnie `openai`)
- `README.md` - instrukcja instalacji/uruchomienia dla usera (po polsku)
- `transkrypcja.txt` - generowany w runtime, cała transkrypcja dnia
- `hasla_wykryte.csv` - generowany w runtime, wyniki analiz LLM

## Kluczowe stałe konfiguracyjne (góra `radio_transcriber.py`)
- `STREAM_URL = "https://stream.task.gda.pl:8443/rg1"` - potwierdzony,
  realny strumień Radia Gdańsk (ze strony radiogdansk.pl/sluchaj-online)
- `SLOTS` - lista 3 okien z regulaminu (id, name, start, end)
- `BUFFER_MINUTES = 10`, `CHECK_DELAY_MINUTES = 1`,
  `ENABLE_FALLBACK_CHECK = True`
- `STOP_AFTER = None` - **celowo wyłączone na czas testów** (user chciał,
  żeby transkrypcja leciała cały dzień bez limitu, żeby sprawdzić czy
  działa). Docelowo można ustawić np. `"13:30"`.
- `LLM_PROVIDER = "anthropic"`, `ANTHROPIC_MODEL = "claude-haiku-4-5-20251001"`
  (user ma klucze do obu, Anthropic i OpenAI, ale Anthropic jest domyślny)
- Wymagane zmienne środowiskowe: `ANTHROPIC_API_KEY` (lub `OPENAI_API_KEY`
  przy przełączeniu providera)

## Status / co jeszcze do zrobienia
- [ ] User jeszcze nie testował na żywo - następny krok to test z fikcyjnym
  slotem obejmującym najbliższe kilka minut (opisane w README, sekcja "Jak
  to przetestować od razu") - sprawdzić czy: ffmpeg łapie strumień, whisper
  transkrybuje sensownie po polsku, zapytanie do LLM leci i wraca bez
  błędu, CSV się poprawnie zapisuje.
- [ ] Nie testowano jeszcze jakości transkrypcji polskiej mowy radiowej
  modelem `small` - jeśli jakość będzie słaba, rozważyć `medium`.
- [ ] Warto rozważyć dodanie prostego powiadomienia (np. na telefon), gdy
  hasło zostanie wykryte, zamiast konieczności zaglądania do CSV ręcznie -
  user o to jeszcze nie prosił, ale to naturalny następny krok.
- [ ] Regulamin wymaga wysłania zgłoszenia (SMS/WhatsApp) PO wszystkich 3
  hasłach w oknie 7:00-16:00 - to wciąż robi user ręcznie, bot tego nie
  automatyzuje (i nie powinien - dane kontaktowe/tożsamość zgłaszającego).

## Uwagi dla Claude przy dalszej pracy
- Kod jest pojedynczym plikiem, bez frameworków - trzymaj ten styl przy
  poprawkach, chyba że user poprosi o rozbudowę.
- Wszystkie komunikaty w konsoli i pliki wynikowe są po polsku (user pisze
  po polsku) - zachowaj tę konwencję w dalszych zmianach.
- User jest świadomy, że warto sprawdzić regulamin pod kątem dozwolonych
  metod - już to omówiliśmy, nie trzeba tego powtarzać przy każdej zmianie.