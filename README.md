# Menedżer obrazów — sortownia zbioru ewaluacyjnego

Samodzielna aplikacja Windows/Python. Sprawdza SHA-256 obrazów względem **scen źródłowych** datasetów modeli `.alprmodel`, następnie pozwala ręcznie kopiować pozostałe obrazy do nazwanych kubełków. Nie wykonuje OCR ani klasyfikacji DAY/NIGHT.

## Uruchomienie

Wymagania: Python 3.11 lub nowszy z Tkinter oraz Pillow. Sprawdzono na Pythonie 3.12, Tk 8.6.13 i Pillow 12.1.0.

```powershell
git clone https://github.com/rszuder/menadzer_obrazow.git
Set-Location menadzer_obrazow
python -m pip install -r requirements.txt
python run_eval_sorter.py
```

Jeśli repozytorium jest już pobrane, wykonaj dwa ostatnie polecenia w jego katalogu głównym.

Można też uruchomić `Uruchom_sortownie.bat` dwuklikiem. Ten launcher korzysta z `pythonw`, bez konsoli. Aplikacja nie importuje `start4`, PyTorch, OpenCV ani runtime modeli.

## Obsługa

1. W zakładce **Przygotowanie** dodaj jeden lub kilka pakietów `.alprmodel`. Obsługiwane są pojedyncze modele `alpr.model.v1` i pełne pakiety `alpr.package.v1`, wraz z modelami potomnymi.
2. Sprawdź rolę, identyfikatory modelu/datasetu, liczbę SHA i status inventory. Kolumny tabeli można rozszerzać i przewijać poziomo.
3. Wybierz katalog kandydatów i osobny katalog wyjściowy. Żaden z tych katalogów nie może zawierać drugiego. Skanowanie obejmuje podkatalogi i formaty JPG/JPEG, PNG, WEBP, BMP, TIF/TIFF.
4. Domyślnie wykluczają wszystkie splity: `train`, `val`, `test`. Wyłączenie splitu usuwa jego udział w wykluczeniach. Wyłączenie wszystkich oznacza brak wykluczeń przez modele.
5. Dodaj własne kubełki lub zmień domyślne DAY/NIGHT. Nazwy muszą być bezpieczne w Windows i unikalne bez względu na wielkość liter. Zmiana nazwy i usuwanie dotyczą pustych kubełków.
6. Naciśnij **Skanuj**. Skanowanie działa w tle, pokazuje postęp i można je anulować.
7. W zakładce **Sortowanie** wybierz kubełek przyciskiem lub klawiszem `1`–`9`. Obraz zostanie skopiowany i pojawi się następny. Przy większej liczbie kubełków użyj poziomego przewijania przycisków.
8. **Odrzuć / R** zapisuje decyzję bez tworzenia kopii. **Cofnij / Ctrl+Z** przywraca poprzedni obraz i usuwa wyłącznie niezmienioną kopię należącą do sortera. Zmieniona lub zastąpiona kopia jest chroniona przed usunięciem.
9. Zamknij okno. Aby wrócić, wybierz ten sam output i potwierdź **Wznów**, albo użyj przycisku **Wznów sesję z outputu**. Modele, inventory, filtry, kubełki, kolejka, historia Undo i liczniki pochodzą z zapisanego stanu. Oryginalne pliki pakietów nie muszą być nadal dostępne; w sesji pozostają ich SHA i inventory użyte podczas skanu.

Modele, katalogi i filtry są zamrożone w aktywnej sesji. Aby je zmienić, użyj **Zakończ sesję / nowe ustawienia** i wskaż nowy output. Zmiana bajtów obrazu źródłowego po skanie blokuje jego skopiowanie.

## Znaczenie inventory i ograniczenia

SHA dotyczy bajtów pliku. Zmieniona nazwa nie ukrywa overlapu, ale ponowna kompresja lub edycja obrazu zmienia SHA. To kontrola dokładnej tożsamości plików scen, nie detektor podobieństwa wizualnego.

MZ porównuje SHA pełnej sceny wskazane przez `provenance.source_image_id = img-sha256-<64 hex>` lub wiarygodne `source_image_sha256`. Hash cropu nigdy nie zastępuje hasha sceny. Augmentacje z jawną mapą pochodzenia są wiązane z pierwotną sceną. Lista `artifact_hashes` służy audytowi artefaktów, nie wykluczaniu scen.

Stare pakiety pozostają czytelne, lecz pokazują **„Brak dokładnego inventory SHA — overlap nie może być potwierdzony”**. Tak samo traktowane jest inventory niepełne lub brak inventory któregokolwiek wybranego modelu. Można wykonać skan i obejrzeć znane wykluczenia, ale przydzielanie do kubełków jest zablokowane. Nie ma automatycznego uznawania takiego zbioru za niezależny.

Zakres inventory to udokumentowane datasety treningowe projektu. Nie poświadcza ono nieznanego korpusu pretrainingu YOLO. Dodatkowy dataset wcześniejszego etapu fine-tuningu bez dostępnego inventory powoduje status `partial` i blokadę przydzielania.

Nowy eksport w `start4` zamieszcza `training_source_hashes.json` obok manifestu pojedynczego modelu. Nowe snapshoty treningowe zachowują listę źródeł. Dla historycznych runów rekonstrukcja jest dopuszczalna tylko z zamrożonego snapshotu, po sprawdzeniu zgodności fingerprintów przed i po odczycie. Sam fingerprint policzony dopiero podczas eksportu nie stanowi dowodu historycznego. Żadna migracja wcześniejszych historii nie jest wykonywana.

## Output i odporność na przerwanie

```text
output/
  DAY/                       # kopie z unikalnymi nazwami, bez nadpisywania
  NIGHT/
  sorting_session.json       # stan główny, pakiety + SHA, inventory, filtry, historia
  sorting_manifest.json      # aktualne rekordy + historia zdarzeń
  sorting_manifest.csv       # wszystkie ścieżki kandydatów i ich aktualne decyzje
  eval_sorter.log             # błędy i pełne tracebacki
  .sorter.lock                # blokada przed równoczesnym otwarciem outputu
```

JSON i CSV są zapisywane przez plik tymczasowy i `replace`. Po wznowieniu manifesty są odtwarzane ze stanu głównego. W trakcie kopiowania może istnieć `.sorter-copy.json`: pozwala dokończyć już wybraną decyzję po awarii procesu. Undo używa dziennika sprzątania, sprawdza tożsamość pliku i jego SHA. Awaria jeszcze przed utworzeniem dziennika może pozostawić ukryty plik `.sorter-*.tmp`; nie jest on obrazem wyjściowym ani częścią zatwierdzonego zbioru. Sorter nie usuwa nieznanych plików. Puste katalogi kubełków mogą pozostać po Undo lub usunięciu kubełka.

Decyzje w manifeście: `pending`, `bucket`, `rejected`, `excluded_model_overlap`, `duplicate_candidate`, `unreadable`. Pola CSV: `source_path`, `source_relative_path`, `candidate_sha256`, `decision`, `bucket_name`, `output_path`, `timestamp`, `overlap_split`, `overlap_package_ids`, `overlap_model_ids`, `overlap_roles`. Listy są zapisane jako JSON w polach CSV. Daty mają strefę UTC. Pełna historia assign/reject/undo jest w JSON.

Nie powstaje folder REJECTED. Źródła są otwierane tylko do odczytu. Błędy przed wybraniem outputu są zapisywane w `%TEMP%\alpr_eval_sorter_startup.log`.

## Schemat sidecara

Dokładna definicja: [training_source_hashes.schema.json](schema/training_source_hashes.schema.json). Przykład:

```json
{
  "schema": "alpr.training_source_hashes.v1",
  "dataset_id": "DS-MZ-020C480CE8",
  "role": "character",
  "source_scene_hashes": [
    {"sha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "splits": ["train", "val"]}
  ],
  "artifact_hashes": [
    {"sha256": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb", "split": "train", "kind": "crop"},
    {"sha256": "cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc", "split": "val", "kind": "crop"}
  ],
  "sample_count": 2,
  "unresolved_source_count": 0,
  "unresolved_dataset_count": 0,
  "enumeration_error_count": 0,
  "status": "complete",
  "capture": "reconstructed_from_verified_snapshot"
}
```

`source_scene_hashes` ma jeden rekord na SHA, z sumą wszystkich splitów, i jest sortowane według SHA. `artifact_hashes` ma rekord na wejście treningowe/split: dwa różne pliki o identycznych bajtach nadal stanowią dwa artefakty. `sample_count` liczy wejścia, a `unresolved_source_count` wejścia bez ustalonej sceny. `unresolved_dataset_count` liczy inne nierozstrzygnięte datasety w lineage; `enumeration_error_count` błędy enumeracji/metadanych. Status to `complete`, `partial` albo `unavailable`. `capture` opisuje pochodzenie danych lub powód braku inventory. Sidecar nie zawiera lokalnych ścieżek treningowych.

Manifest modelu ma tylko odwołanie:

```json
"training_source_inventory": {
  "schema": "alpr.training_source_hashes.v1",
  "file": "training_source_hashes.json",
  "sha256": "<SHA-256 dokładnych bajtów sidecara>",
  "source_scene_hash_count": 1004,
  "artifact_hash_count": 1136
}
```

Pełny pakiet przechowuje sidecar wewnątrz child `.alprmodel`. Listy SHA nie są kopiowane do root manifestu pełnego pakietu ani do kopii proweniencji w manifeście modelu. Pozostaje limit Androida **2 MiB** dla root manifestu pakietu ALPR. Czytnik sprawdza sumy inventory, pakietów potomnych i kopii child manifestów, role/identyfikatory oraz bezpieczne ścieżki ZIP.

## Test ręczny

1. W `start4` wyeksportuj MZ przez istniejący eksport mobilny. Przy starym runie jego dataset musi nadal zgadzać się z zamrożonym snapshotem; inaczej inventory pozostanie niedostępne.
2. Przygotuj nowy katalog z pełnym obrazem źródłowym jednego cropu treningowego, dwoma nowymi obrazami i kopią jednego nowego obrazu pod inną nazwą.
3. Załaduj model, wybierz katalog kandydatów i pusty output. Pozostaw zaznaczone train/val/test.
4. Utwórz DAY/NIGHT i uruchom skan. Oczekiwane: 4 obrazy, 1 overlap, 1 duplikat, 2 do sortowania.
5. Przypisz po jednym do DAY/NIGHT. Wykonaj Ctrl+Z i przypisz ponownie. Sprawdź liczniki i kopie.
6. Zamknij aplikację, wybierz ten sam output i wznów. Oczekiwane: DAY=1, NIGHT=1, brak kolejki; wszystkie 4 ścieżki w CSV/JSON.
7. Osobno sprawdź R i Ctrl+Z: brak kopii przy reject, przywrócenie obrazu po Undo.

Lokalne artefakty testów znajdują się w ignorowanym `acceptance_output` i nie są publikowane w repozytorium. Własny zestaw próbny przygotuj według powyższych kroków; szczegóły wykonanej walidacji opisuje [RAPORT_WDROZENIA.md](RAPORT_WDROZENIA.md).

## Testy automatyczne

```powershell
python -m pip install -r requirements-dev.txt
python -m pytest tests -q --basetemp=.pt_manual_check
```

`--basetemp` wskazuje katalog przeznaczony wyłącznie na dane tymczasowe testów. Testy GUI wymagają działającego Tk i sesji graficznej Windows.

## Architektura

- `alpr_eval_sorter/packages.py`: czytnik ZIP, walidacja integralności, inventory i unia źródłowych SHA.
- `alpr_eval_sorter/core.py`: skan, niezależny od GUI stan sesji, kopie, kubełki, audit, Undo, Resume i dziennik awarii.
- `alpr_eval_sorter/ui.py`: Tkinter, duży podgląd Pillow, skróty i kolejka komunikatów z wątków roboczych.
- W `start4`: `training/source_inventory.py` buduje inventory; `model_provenance.py` zamraża je w snapshotach; `mobile_model_exporter.py` zapisuje i weryfikuje sidecar. Runtime modeli, Android oraz workflow PZ2/PZ3/GT pozostają poza zakresem zmian.
