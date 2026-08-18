#!/usr/bin/env python3
"""
Radio Gdańsk - transkrypcja + wykrywanie haseł "Wakacyjne Bingo Radia Gdańsk"
------------------------------------------------------------------------------
ARCHITEKTURA (żeby nie marnować zapytań do LLM):

  - TRANSKRYPCJA (Whisper) działa CAŁY CZAS, od startu skryptu, niezależnie
    od okien konkursowych. To jest tanie/lokalne, więc nie ma powodu tego
    ograniczać - zwłaszcza teraz, na etapie testowania.

  - LLM (Claude) NIE sprawdza pojedynczych fragmentów na bieżąco. Zamiast
    tego, dla każdego z 3 okien z regulaminu:
        1. hasło: 07:00-08:00
        2. hasło: 10:00-11:00
        3. hasło: 12:00-13:00
    skrypt czeka do CHECK_DELAY_MINUTES minut PO zakończeniu okna (domyślnie
    1 minuta, czyli np. 08:01 dla pierwszego okna), a wtedy wysyła do LLM
    CAŁĄ zebraną w tym oknie transkrypcję naraz i prosi o wyciągnięcie hasła.

    To daje w normalnym dniu dokładnie 3 zapytania do API.

  - Opcjonalny "fallback": jeśli o np. 08:01 LLM nic nie znajdzie (bo
    audycja się spóźniła), skrypt spróbuje jeszcze raz pod koniec marginesu
    bezpieczeństwa (domyślnie 08:10). W typowym dniu i tak 3 zapytania,
    w najgorszym razie 6.

WYNIKOWE PLIKI:
  - transkrypcja.txt   - cała transkrypcja, linie numerowane (#0007 [...] ...)
  - hasla_wykryte.csv  - wynik analizy każdego okna: hasło, pewność, numery
                          linii transkryptu które LLM wskazał jako źródło,
                          i notatka (np. o rozbieżnościach między
                          powtórzeniami hasła w tym samym oknie)

WYMAGANIA:
  - ffmpeg w PATH
  - pip install -r requirements.txt
  - ANTHROPIC_API_KEY jako zmienna środowiskowa (albo OPENAI_API_KEY, jeśli
    zmienisz LLM_PROVIDER poniżej na "openai")

URUCHOMIENIE:
  export ANTHROPIC_API_KEY="sk-ant-..."   # Linux/Mac
  set ANTHROPIC_API_KEY=sk-ant-...        # Windows (cmd)
  python radio_transcriber.py

Zatrzymanie: Ctrl+C (albo automatycznie o STOP_AFTER, jeśli ustawione).
"""

import csv
import json
import os
import re
import signal
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path


def _load_dotenv(path: Path = Path(".env")) -> None:
    """Wczytuje KLUCZ=WARTOŚĆ z lokalnego pliku .env do os.environ.

    Nie nadpisuje zmiennych już ustawionych w środowisku. Brak pliku .env
    nie jest błędem - w takim wypadku liczy się zwykła zmienna środowiskowa.
    """
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


_load_dotenv()

# konsola Windows (cp1250) nie potrafi wypisać emoji (np. 🔔 przy wykrytym
# haśle) ani niektórych znaków - bez tego skrypt wywalałby się z
# UnicodeEncodeError dokładnie w momencie znalezienia hasła
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

# ---------------------------------------------------------------------------
# KONFIGURACJA
# ---------------------------------------------------------------------------

STREAM_URL = "https://stream.task.gda.pl:8443/rg1"

CHUNK_SECONDS = 30       # długość fragmentu audio do transkrypcji
MODEL_SIZE = "small"     # "small"/"medium"/"large-v3" - patrz README
LANGUAGE = "pl"

WORK_DIR = Path("radio_chunks")
TRANSCRIPT_FILE = Path("transkrypcja.txt")
HASLA_CSV = Path("hasla_wykryte.csv")

# Okna czasowe wg regulaminu "Wakacyjne Bingo Radia Gdańsk"
SLOTS = [
    {"id": 1, "name": "pierwsze hasło", "start": "07:00", "end": "08:00"},
    {"id": 2, "name": "drugie hasło", "start": "10:00", "end": "11:00"},
    {"id": 3, "name": "trzecie hasło", "start": "12:00", "end": "13:00"},
]

# margines wokół okna, w którym zbieramy transkrypcję jako "należącą" do
# danego hasła (np. gdyby prowadzący ogłosił hasło chwilę przed/po oknie).
# Podniesione z 10 do 30 - trzecie hasło może dziś paść z opóźnieniem po 13:00.
BUFFER_MINUTES = 30

# ile minut PO zakończeniu okna uruchomić główne sprawdzenie LLM
# (to jest to "8:01" z Twojego przykładu)
CHECK_DELAY_MINUTES = 1

# czy robić dodatkowe (zapasowe) sprawdzenie pod koniec marginesu
# bezpieczeństwa, jeśli główne sprawdzenie nic nie znalazło
ENABLE_FALLBACK_CHECK = True

# automatyczne zatrzymanie CAŁEGO skryptu (transkrypcji + LLM) o tej
# godzinie - wyłączone na prośbę usera: trzecie hasło (12:00-13:00) może
# paść z opóźnieniem po 13:00, więc transkrypcja ma lecieć dalej bez limitu
# aż do ręcznego zatrzymania.
STOP_AFTER = None

# --- LLM do ekstrakcji hasła z transkrypcji całego okna ---------------------
LLM_PROVIDER = "anthropic"           # "anthropic" albo "openai"
ANTHROPIC_MODEL = "claude-haiku-4-5-20251001"   # szybki/tani model do ekstrakcji
OPENAI_MODEL = "gpt-4o-mini"         # jeśli wybierzesz openai - sprawdź, czy
                                      # to wciąż aktualna nazwa modelu

EXTRACTION_PROMPT = """Poniżej jest transkrypcja audycji Radia Gdańsk z okna \
czasowego {window_start}-{window_end} (automatyczna transkrypcja mowy, może \
zawierać drobne błędy). Każda linia jest oznaczona numerem w nawiasach \
kwadratowych, np. [L0007].

Zgodnie z regulaminem konkursu "Wakacyjne Bingo Radia Gdańsk", w tym oknie \
prowadzący ogłasza JEDNO hasło konkursowe, zwykle formułą typu: \
"Dzisiejsze hasło to...", "Dzisiejsze pierwsze słowo bingo to...", \
"drugie słowo bingo to...", "trzecie hasło to...". Hasło może paść raz albo \
kilka razy w tym oknie.

Transkrypcja okna:
---
{text}
---

Znajdź ogłoszenie hasła i wyodrębnij SAMO hasło (bez otoczki typu \
"dzisiejsze hasło to"). Jeśli hasło pada więcej niż raz, sprawdź czy za \
każdym razem brzmi identycznie - jeśli nie, opisz to krótko w polu "note".
Jeśli w transkrypcji nie ma żadnego ogłoszenia hasła, zwróć is_announcement: false.
WAŻNE: jeśli is_announcement jest true, pole "lines" MUSI zawierać przynajmniej \
jeden numer linii (tej z faktycznym ogłoszeniem hasła) - nawet jeśli hasło \
padło tylko raz.

Odpowiedz WYŁĄCZNIE obiektem JSON, bez żadnego dodatkowego tekstu, dokładnie \
w tym formacie:
{{"is_announcement": true/false, "keyword": "..." lub null, "confidence": "high"/"medium"/"low", "lines": [numery linii z ogłoszeniem/wystąpieniami hasła], "note": "krótka notatka albo pusty string"}}
"""

# ---------------------------------------------------------------------------

WORK_DIR.mkdir(exist_ok=True)
# posprzątaj kawałki audio z ewentualnego poprzedniego (np. przerwanego) uruchomienia -
# inaczej pętla niżej myli się co do tego, który plik ffmpeg aktualnie zapisuje
# (bierze pod uwagę "ostatni pod względem nazwy", a to może być taki stary śmieć)
# i czyta nowe pliki zanim ffmpeg skończy je zapisywać
for _stale in WORK_DIR.glob("chunk_*.wav"):
    _stale.unlink()
line_counter = 0
if TRANSCRIPT_FILE.exists():
    # przy restarcie w środku dnia kontynuuj numerację zamiast zaczynać od
    # #0001 - inaczej nowe linie dublowałyby numery już użyte w pliku i
    # odniesienia w hasla_wykryte.csv przestałyby być jednoznaczne
    _existing_lines = TRANSCRIPT_FILE.read_text(encoding="utf-8").splitlines()
    if _existing_lines:
        line_counter = int(_existing_lines[-1].split()[0].lstrip("#"))
all_lines = {}          # line_no -> text  (do cytowania w CSV)
slot_texts = {slot["id"]: [] for slot in SLOTS}   # slot_id -> [(line_no, text), ...]
slot_state = {slot["id"]: {"primary_done": False, "fallback_done": False, "found": False} for slot in SLOTS}


def start_ffmpeg_segmenter() -> subprocess.Popen:
    pattern = str(WORK_DIR / "chunk_%05d.wav")
    cmd = [
        "ffmpeg", "-loglevel", "error", "-y",
        # ffmpeg na Windows nie ma dostępu do systemowego magazynu certyfikatów,
        # więc nie potrafi zweryfikować łańcucha certyfikatów tego (poprawnego)
        # serwera Icecast - stąd wyłączenie weryfikacji dla tego jednego, znanego,
        # publicznego strumienia audio (bez danych wrażliwych).
        "-tls_verify", "0",
        "-i", STREAM_URL,
        "-ac", "1", "-ar", "16000",
        "-f", "segment", "-segment_time", str(CHUNK_SECONDS), "-reset_timestamps", "1",
        pattern,
    ]
    return subprocess.Popen(cmd)


def slot_window_bounds(slot: dict, now: datetime):
    start = datetime.combine(now.date(), datetime.strptime(slot["start"], "%H:%M").time())
    end = datetime.combine(now.date(), datetime.strptime(slot["end"], "%H:%M").time())
    return start, end


def current_slot(now: datetime):
    """Zwraca slot, do którego należy przypisać transkrybowany właśnie fragment
    (okno z regulaminu rozszerzone o BUFFER_MINUTES w obie strony)."""
    for slot in SLOTS:
        start, end = slot_window_bounds(slot, now)
        if start - timedelta(minutes=BUFFER_MINUTES) <= now <= end + timedelta(minutes=BUFFER_MINUTES):
            return slot
    return None


def should_stop(now: datetime) -> bool:
    if not STOP_AFTER:
        return False
    stop_time = datetime.combine(now.date(), datetime.strptime(STOP_AFTER, "%H:%M").time())
    return now >= stop_time


def write_transcript_line(timestamp: str, text: str) -> int:
    global line_counter
    line_counter += 1
    with open(TRANSCRIPT_FILE, "a", encoding="utf-8") as f:
        f.write(f"#{line_counter:04d} [{timestamp}] {text}\n")
    all_lines[line_counter] = text
    return line_counter


def ensure_csv_header():
    if not HASLA_CSV.exists():
        with open(HASLA_CSV, "w", encoding="utf-8", newline="") as f:
            writer = csv.writer(f)
            writer.writerow([
                "slot", "okno_czasowe", "czas_sprawdzenia", "typ_sprawdzenia",
                "haslo", "pewnosc", "linie_transkryptu", "notatka", "fragment_zrodlowy",
            ])


def append_csv_row(row: list):
    with open(HASLA_CSV, "a", encoding="utf-8", newline="") as f:
        csv.writer(f).writerow(row)


def extract_keyword_anthropic(prompt: str) -> dict:
    from anthropic import Anthropic
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        raise RuntimeError("Brak zmiennej środowiskowej ANTHROPIC_API_KEY.")
    client = Anthropic(api_key=api_key)
    resp = client.messages.create(
        model=ANTHROPIC_MODEL,
        max_tokens=500,
        messages=[{"role": "user", "content": prompt}],
    )
    return _parse_llm_json(resp.content[0].text.strip())


def extract_keyword_openai(prompt: str) -> dict:
    from openai import OpenAI
    api_key = os.environ.get("OPENAI_API_KEY")
    if not api_key:
        raise RuntimeError("Brak zmiennej środowiskowej OPENAI_API_KEY.")
    client = OpenAI(api_key=api_key)
    resp = client.chat.completions.create(
        model=OPENAI_MODEL,
        max_tokens=500,
        messages=[{"role": "user", "content": prompt}],
    )
    return _parse_llm_json(resp.choices[0].message.content.strip())


def _parse_llm_json(raw: str) -> dict:
    raw = raw.strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(json)?", "", raw).rstrip("`").strip()
    try:
        data = json.loads(raw)
        lines = data.get("lines") or []
        # LLM czasem zwraca numer linii w formacie z promptu (np. "L0025"
        # zamiast 25) - wyciągamy same cyfry zamiast odrzucać taki wpis
        lines = [int(digits) for x in lines if (digits := re.sub(r"\D", "", str(x)))]
        return {
            "is_announcement": bool(data.get("is_announcement")),
            "keyword": data.get("keyword"),
            "confidence": data.get("confidence", "low"),
            "lines": lines,
            "note": data.get("note", "") or "",
        }
    except (json.JSONDecodeError, AttributeError, TypeError):
        return {"is_announcement": False, "keyword": None, "confidence": "low", "lines": [], "note": ""}


def extract_keyword(prompt: str) -> dict:
    if LLM_PROVIDER == "openai":
        return extract_keyword_openai(prompt)
    return extract_keyword_anthropic(prompt)


def run_window_analysis(slot: dict, label: str):
    texts = slot_texts.get(slot["id"], [])
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    if not texts:
        print(f"[{slot['name']}] {label}: brak transkrypcji w tym oknie - pomijam.")
        return

    context = "\n".join(f"[L{ln:04d}] {t}" for ln, t in texts)
    prompt = EXTRACTION_PROMPT.format(window_start=slot["start"], window_end=slot["end"], text=context)

    try:
        result = extract_keyword(prompt)
    except Exception as e:
        print(f"[błąd LLM przy analizie okna \"{slot['name']}\"]: {e}")
        return

    slot_state[slot["id"]]["found"] = result["is_announcement"]

    if not result["is_announcement"] or not result["keyword"]:
        print(f"[{slot['name']}] {label}: LLM nie znalazł ogłoszenia hasła.")
        append_csv_row([
            slot["id"], f"{slot['start']}-{slot['end']}", now_str, label,
            "", result["confidence"], "", result["note"], "",
        ])
        return

    keyword = result["keyword"].strip()
    lines = result["lines"]
    snippet = " | ".join(f"L{ln}: {all_lines.get(ln, '')}" for ln in lines) if lines else "(LLM nie wskazał numerów linii)"

    print(f"🔔 [{slot['name']}] {label}: wykryte hasło \"{keyword}\" "
          f"(pewność: {result['confidence']}, linie: {lines or '?'})")
    if result["note"]:
        print(f"   uwaga LLM: {result['note']}")

    append_csv_row([
        slot["id"], f"{slot['start']}-{slot['end']}", now_str, label,
        keyword, result["confidence"], ",".join(map(str, lines)), result["note"], snippet,
    ])


def check_slot_checkpoints(now: datetime):
    for slot in SLOTS:
        _start, end = slot_window_bounds(slot, now)
        state = slot_state[slot["id"]]

        primary_time = end + timedelta(minutes=CHECK_DELAY_MINUTES)
        if not state["primary_done"] and now >= primary_time:
            run_window_analysis(slot, "główne sprawdzenie")
            state["primary_done"] = True

        if ENABLE_FALLBACK_CHECK and not state["found"] and not state["fallback_done"]:
            fallback_time = end + timedelta(minutes=BUFFER_MINUTES)
            if now >= fallback_time:
                run_window_analysis(slot, "sprawdzenie zapasowe")
                state["fallback_done"] = True


def transcribe_chunk(model, path: Path):
    segments, _info = model.transcribe(str(path), language=LANGUAGE, beam_size=5)
    text = " ".join(seg.text.strip() for seg in segments).strip()
    if not text:
        return

    now = datetime.now()
    timestamp = now.strftime("%Y-%m-%d %H:%M:%S")
    line_no = write_transcript_line(timestamp, text)
    print(f"[{timestamp}] {text}")

    slot = current_slot(now)
    if slot is not None:
        slot_texts[slot["id"]].append((line_no, text))


def transcriber_loop(model):
    processed = set()
    print(f"Nasłuchuję (transkrypcja cały czas). Transkrypcja -> {TRANSCRIPT_FILE.resolve()}")
    print(f"Wykryte hasła (analiza LLM ~{CHECK_DELAY_MINUTES} min po każdym oknie) -> {HASLA_CSV.resolve()}")
    while True:
        now = datetime.now()
        if should_stop(now):
            print(f"Osiągnięto godzinę zakończenia ({STOP_AFTER}). Kończę.")
            return

        chunks = sorted(WORK_DIR.glob("chunk_*.wav"))
        # nie ruszamy ostatniego pliku - ffmpeg może go jeszcze dopisywać
        for chunk in chunks[:-1] if len(chunks) > 1 else []:
            if chunk in processed:
                continue
            try:
                transcribe_chunk(model, chunk)
            except Exception as e:
                print(f"[błąd transkrypcji {chunk.name}]: {e}")
            processed.add(chunk)
            try:
                chunk.unlink()
            except OSError:
                pass

        check_slot_checkpoints(now)
        time.sleep(5)


def main():
    ensure_csv_header()
    print("Ładowanie modelu Whisper (przy pierwszym uruchomieniu pobierze się z sieci)...")
    from faster_whisper import WhisperModel
    model = WhisperModel(MODEL_SIZE, device="cpu", compute_type="int8")

    print(f"Łączę się ze strumieniem: {STREAM_URL}")
    ffmpeg_proc = start_ffmpeg_segmenter()

    def handle_sigint(_sig, _frame):
        print("\nZatrzymywanie...")
        ffmpeg_proc.terminate()
        sys.exit(0)

    signal.signal(signal.SIGINT, handle_sigint)

    try:
        transcriber_loop(model)
    finally:
        ffmpeg_proc.terminate()


if __name__ == "__main__":
    main()
