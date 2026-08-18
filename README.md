# Transkrypcja Radia Gdańsk + wykrywanie haseł "Wakacyjne Bingo"

## Jak to teraz działa

**Transkrypcja (Whisper) działa cały czas**, od uruchomienia skryptu, bez
przerw - to jest lokalne i nic nie kosztuje, więc nie ma powodu jej
ograniczać. Trafia na bieżąco do `transkrypcja.txt` (linie numerowane,
np. `#0007 [2026-08-18 07:14:03] ...`).

**LLM (Claude) NIE sprawdza każdego fragmentu na bieżąco.** Zamiast tego,
dla każdego z 3 okien z regulaminu:

| Okno | Godziny |
|---|---|
| 1. hasło | 07:00–08:00 |
| 2. hasło | 10:00–11:00 |
| 3. hasło | 12:00–13:00 |

skrypt czeka `CHECK_DELAY_MINUTES` (domyślnie 1 minutę) po zakończeniu
okna — czyli np. **08:01** dla pierwszego okna — i dopiero wtedy wysyła do
LLM CAŁĄ zebraną w tym oknie transkrypcję naraz, z prośbą o wyciągnięcie
hasła. To daje **3 zapytania do API dziennie** w normalnej sytuacji.

Jeśli o 08:01 LLM nic nie znajdzie (np. bo audycja się spóźniła), skrypt
robi jeszcze jedno, zapasowe sprawdzenie pod koniec marginesu
bezpieczeństwa (domyślnie 08:10). W typowym dniu i tak 3 zapytania,
w najgorszym razie 6.

## Pliki wynikowe

- **`transkrypcja.txt`** — cała transkrypcja, linia po linii, ponumerowana.
- **`hasla_wykryte.csv`** — po jednym wierszu na każde sprawdzenie okna:
  numer okna, godziny okna, kiedy sprawdzono, typ sprawdzenia (główne /
  zapasowe), wykryte hasło, pewność LLM, numery linii transkryptu na
  których LLM oparł odpowiedź, ewentualna notatka (np. o rozbieżnościach
  między kilkukrotnym podaniem hasła) i cytowany fragment źródłowy —
  żebyś mógł to zweryfikować w `transkrypcja.txt`.

## Instalacja (jednorazowo)

1. **ffmpeg** w PATH:
   - Windows: `winget install ffmpeg`
   - macOS: `brew install ffmpeg`
   - Linux: `sudo apt install ffmpeg`

2. **Zależności Pythona** (Python 3.9+):
   ```
   pip install -r requirements.txt
   ```

3. **Klucz API**: skopiuj `.env.example` do `.env` i wklej tam swój klucz
   (skrypt sam go wczyta przy starcie, nie trzeba nic eksportować):
   ```
   cp .env.example .env        # Windows: copy .env.example .env
   ```
   ```
   ANTHROPIC_API_KEY=sk-ant-...
   ```
   `.env` jest w `.gitignore` - nie trafia do repo, bo to publiczne repo.
   Alternatywnie, zwykła zmienna środowiskowa też działa (ma pierwszeństwo
   przed `.env`):
   ```
   export ANTHROPIC_API_KEY="sk-ant-..."      # Linux/Mac
   set ANTHROPIC_API_KEY=sk-ant-...           # Windows (cmd)
   ```
   Chcesz OpenAI zamiast tego? W `radio_transcriber.py` ustaw
   `LLM_PROVIDER = "openai"` i wpisz `OPENAI_API_KEY` do `.env` (sprawdź też,
   czy `OPENAI_MODEL` w skrypcie to wciąż aktualna nazwa modelu).

## Uruchomienie

```
python radio_transcriber.py
```

`STOP_AFTER = "13:30"` - skrypt zatrzymuje się sam po ostatnim oknie
(12:00-13:00) + margines na sprawdzenie zapasowe, żeby nie mielić
transkrypcji (i CPU) do wieczora bez potrzeby. Odpal go **przed 7:00**
(najlepiej z zapasem, np. 6:55) - transkrybuje tylko to, co leci na żywo od
momentu startu, więc spóźniony start = przegapiony początek pierwszego
okna. Chcesz bez limitu (np. do własnych testów)? Ustaw `STOP_AFTER = None`.

## Jak to przetestować od razu, bez czekania do 7:00 rano

Najprościej: tymczasowo dodaj do `SLOTS` fikcyjne okno obejmujące
najbliższe kilka minut, np. jeśli teraz jest 14:32:

```python
SLOTS = [
    {"id": 99, "name": "TEST", "start": "14:30", "end": "14:33"},
    {"id": 1, "name": "pierwsze hasło", "start": "07:00", "end": "08:00"},
    ...
]
```

Uruchom skrypt, poczekaj do 14:34 (czyli `end` + `CHECK_DELAY_MINUTES`) i
zobacz, czy w konsoli i w `hasla_wykryte.csv` pojawi się wynik analizy
(nawet jeśli to będzie "LLM nie znalazł ogłoszenia hasła" — ważne, żeby
zapytanie w ogóle poleciało i wróciło bez błędu). Potem usuń testowy slot.

## Dostrajanie

W `radio_transcriber.py`, sekcja KONFIGURACJA:
- `CHUNK_SECONDS` — długość fragmentu do transkrypcji,
- `MODEL_SIZE` — `"small"` (szybki, wystarczający na CPU) / `"medium"` /
  `"large-v3"` (dokładniejsze, wolniejsze),
- `BUFFER_MINUTES` — margines wokół okna zaliczany do transkrypcji danego
  hasła + moment sprawdzenia zapasowego,
- `CHECK_DELAY_MINUTES` — ile minut po końcu okna robimy główne
  sprawdzenie LLM (Twoje "8:01"),
- `ENABLE_FALLBACK_CHECK` — wyłącz (`False`), jeśli chcesz mieć twardą
  gwarancję dokładnie 3 zapytań dziennie, kosztem ryzyka że spóźnione
  ogłoszenie zostanie pominięte,
- `STOP_AFTER` — godzina automatycznego zakończenia całego skryptu.

## Uwagi

- Whisper przy pierwszym uruchomieniu pobiera model z internetu, potem
  działa offline. LLM wymaga internetu tylko w momentach sprawdzeń.
- Koszt dzienny powinien być bardzo mały — model Haiku, ~3 zapytania,
  każde to najwyżej kilka tysięcy tokenów transkrypcji.
- Transkrypcja radia z muzyką/jinglami w tle nie zawsze jest idealna —
  stąd numery linii w CSV, żeby móc łatwo zerknąć w kontekst.
