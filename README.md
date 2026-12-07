# ELM327 Tester / Identifier

Aplikacja desktopowa w Pythonie (`CustomTkinter` + `pyserial`) do testowania komend AT, identyfikacji rzeczywistej wersji firmware ELM327 (`v1.0`–`v2.3`) oraz wykrywania klonów (np. dobrych klonów `v1.5` vs okrojonych klonów `v2.1`).

## Funkcje
- **Auto-wykrywanie prędkości transmisji (`Auto`)** dla portów szeregowych (`38400`, `115200`, `9600`, `57600`, `230400`, `500000`) oraz ręczny wybór baud rate.
- **Poprawna obsługa protokołu AT i echa**: reset `ATZ`, wyłączenie echa (`ATE0`), przywracanie ustawień po komendach zmieniających stan (`ATE1`, `ATL1`, `ATH1`, `ATR0`, `ATCTM5`, `ATJTM5`), usuwanie echa nawet przy klonach ignorujących `ATE0`.
- **Walidacja odpowiedzi per komenda**: sprawdzanie `OK`, formatu napięcia (`ATRV`), stanu zapłonu (`ATIGN`), parametrów `ATPPS`, statusu CAN (`ATCS`), zrzutu bufora (`ATBD`) i komend stanowiskowych bez podłączonego auta (`ATKW`).
- **Identyfikacja i klasyfikacja adaptera**: porównanie deklarowanej wersji z `ATI` z faktycznie obsługiwanym podzbiorem komend (`v1.0`–`v2.3`) oraz werdykt autentyczności (**Oryginał / pełna zgodność**, **Dobry klon**, **Słaby / fałszywy klon**, **Brak komunikacji**).
- **Kontrola testu**: pasek postępu z bieżącą komendą oraz przycisk **Przerwij test**.
- **Szczegółowy raport i eksport**: podsumowanie identyfikacji, wersja ELM przy każdej komendzie oraz eksport raportu do plików `.txt` i `.json`.

## Interfejs użytkownika

<p align="center">
  <img src="screenshots/main1.png" width="48%" alt="Interfejs użytkownika">
</p>

### Szczegółowy raport

<p align="center">
  <img src="screenshots/main2.png" width="48%" alt="Szczegółowy raport">
</p>

---

### Mifare Classic

<p align="center">
  <img src="screenshots/tab_mifare_1.png" width="48%" alt="Mifare Classic">
</p>

Import kluczy, odczyt, zapis, analiza Access Bits, Value Blocks oraz formatowanie kart.

---




## Uruchomienie ze źródeł

```bash
python -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python Elm327TesterGui.py
```

## Testy jednostkowe

```bash
pip install -r requirements-dev.txt
pytest -v
```

## Budowanie Windows `.exe` i instalatora NSIS

Automatyczny build Windows (`PyInstaller` + instalator `NSIS`) jest skonfigurowany w [.github/workflows/release.yml](.github/workflows/release.yml) i uruchamia się automatycznie po wypchnięciu taga `v*` (np. `v1.1.0`).
Lokalnie na Windows można użyć:

```powershell
pyinstaller --noconfirm --clean --onefile --windowed --name ELM327Tester --icon assets/elm327_tester.ico --add-data "assets;assets" --collect-all customtkinter Elm327TesterGui.py
makensis /DAPP_VERSION=1.1.0 installer/elm327_tester.nsi
```
