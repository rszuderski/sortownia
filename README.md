# Menedżer obrazów — sortownia zbioru ewaluacyjnego

Samodzielna aplikacja Windows/Python. Sprawdza SHA-256 obrazów względem **scen źródłowych** datasetów modeli `.alprmodel`. Dopuszczone obrazy można swobodnie przeglądać i etykietować w zapisywanym szkicu. Dopiero przycisk **Wykonaj kopiowanie** kopiuje oznaczone obrazy do koszyków; nieoznaczone są pomijane. Nie ma obowiązku odrzucania obrazów. Aplikacja nie wykonuje OCR ani klasyfikacji DAY/NIGHT.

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

Przed skanowaniem wczytaj **Kontrakt eksperymentu…** z pełną listą wymaganych modeli i ich rodziców. Kontrakt jest niezależny od wybranych pakietów. Jego format i zakresy `alpr_pipeline` / `single_stage` opisuje [KONTRAKT_NIEZALEZNOSCI.md](KONTRAKT_NIEZALEZNOSCI.md). Bez zgodnego kontraktu można zapisywać szkic, ale kopiowanie jest zablokowane.

1. W zakładce **Przygotowanie** dodaj jeden lub kilka pakietów `.alprmodel`. Obsługiwane są pojedyncze modele `alpr.model.v1` i pełne pakiety `alpr.package.v1`, wraz z modelami potomnymi.
2. Sprawdź rolę, identyfikatory modelu/datasetu, liczbę SHA i status inventory. Kolumny tabeli można rozszerzać i przewijać poziomo.
3. Wybierz katalog kandydatów i osobny katalog wyjściowy. Żaden z tych katalogów nie może zawierać drugiego. Skanowanie obejmuje podkatalogi i formaty JPG/JPEG, PNG, WEBP, BMP, TIF/TIFF.
4. Do kopiowania niezależnego EVAL wymagane są wszystkie splity: `train`, `val`, `test`. Zawężony filtr jest dostępny do przeglądania, ale blokuje końcowe kopiowanie.
5. Dodaj własne koszyki lub zmień domyślne DAY/NIGHT. Nazwy muszą być bezpieczne w Windows i unikalne bez względu na wielkość liter. Można zmienić nazwę używanej etykiety; zmiana folderów wyjściowych nastąpi dopiero przy kopiowaniu. Usuwać można puste koszyki.
6. Naciśnij **Skanuj**. Skanowanie działa w tle, pokazuje postęp i można je anulować.
7. W zakładce **Sortowanie** przewijaj całą pulę dopuszczonych obrazów: przyciskami Poprzedni/Następny, strzałkami lewo/prawo lub góra/dół, rolką nad podglądem albo suwakiem. Oznaczone obrazy nadal są w tej samej puli. Wykluczone sceny, duplikaty i pliki nieczytelne nie trafiają do przeglądania.
8. Nadaj etykietę klawiszem `1`–`9` lub `0` (dziesiąty koszyk), albo kliknij koszyk myszą. Mały badge na podglądzie pokazuje etykietę. Nadanie etykiety pozostawia bieżący obraz na ekranie. `R` / **Usuń etykietę** przywraca stan bez etykiety, a `Ctrl+Z` cofa ostatnią zmianę etykiety. Żadna z tych czynności nie kopiuje ani nie usuwa obrazu.
9. Szkic zapisuje się automatycznie w tle, razem z aktualną pozycją. **Zapisz szkic** wymusza zapis, a zamknięcie okna czeka na zapis ostatnich zmian. Aby wrócić, wybierz ten sam output i **Wznów**. Odtworzone zostaną modele, inventory, kontrakt, filtry, koszyki, etykiety, pozycja i historia cofania. Do przeglądania wystarcza zapis sesji; przed kopiowaniem oryginalne pakiety muszą być dostępne i niezmienione.
10. Po przejrzeniu puli kliknij **Wykonaj kopiowanie**. Tylko obrazy z etykietą trafią do odpowiednich folderów. Pozostałe zostaną pominięte i pozostaną w szkicu. Można dalej przeglądać i poprawiać szkic, a następnie ponowić kopiowanie.

| Sterowanie | Działanie |
| --- | --- |
| `←` / `↑`, `→` / `↓` | Poprzedni / następny dopuszczony obraz |
| Rolka nad podglądem | Przewijanie obrazów w obu kierunkach |
| `Home`, `End`, suwak | Początek, koniec lub wybrana pozycja w puli |
| `1`–`9`, `0` | Etykieta koszyka 1–10; także przyciski myszy |
| `R` | Usunięcie etykiety |
| `Ctrl+Z` | Cofnięcie ostatniej zmiany etykiety i powrót do tego obrazu |

Podglądy są wczytywane z wyprzedzeniem i przechowywane w ograniczonej pamięci podręcznej. Szybkie przewijanie zastępuje nieaktualne żądania ładowania najnowszym wyborem. Dopóki nowy obraz nie jest widoczny, nadawanie etykiety jest zablokowane, aby nie oznaczyć go na podstawie poprzedniego podglądu. Nawigacja nadal działa.

Przy ponownym kopiowaniu istniejące zgodne kopie są używane ponownie. Zmiana etykiety aktualizuje odpowiedni koszyk, a usunięcie etykiety usuwa poprzednią kopię **dopiero po kliknięciu CTA**. Dotyczy to wyłącznie plików utworzonych przez sorter, o zgodnej tożsamości i SHA. Zmienione kopie i obce pliki pozostają chronione. Licznik przy CTA pokazuje liczbę oznaczonych obrazów; obok widoczna jest liczba wcześniejszych kopii do aktualizacji/usunięcia.

Modele, katalogi i filtry są zamrożone w aktywnej sesji. Aby je zmienić, użyj **Zakończ sesję / nowe ustawienia** i wskaż nowy output. Zmiana bajtów obrazu źródłowego po skanie blokuje jego skopiowanie.

## Znaczenie inventory i ograniczenia

Kompletne inventory dostarczonych pakietów nie jest równoznaczne z pełnym pokryciem eksperymentu. Bramka kopiowania wymaga dodatkowo wszystkich modeli zadeklarowanych w kontrakcie, ich zgodnych SHA inventory oraz pełnego lokalnego rodowodu. Starsze sesje bez kontraktu nie są automatycznie certyfikowane.

SHA dotyczy bajtów pliku. Zmieniona nazwa nie ukrywa overlapu, ale ponowna kompresja lub edycja obrazu zmienia SHA. To kontrola dokładnej tożsamości plików scen, nie detektor podobieństwa wizualnego.

MZ porównuje SHA pełnej sceny wskazane przez `provenance.source_image_id = img-sha256-<64 hex>` lub wiarygodne `source_image_sha256`. Hash cropu nigdy nie zastępuje hasha sceny. Augmentacje z jawną mapą pochodzenia są wiązane z pierwotną sceną. Lista `artifact_hashes` służy audytowi artefaktów, nie wykluczaniu scen.

Stare pakiety pozostają czytelne, lecz pokazują **„Brak dokładnego inventory SHA — overlap nie może być potwierdzony”**. Tak samo traktowane jest inventory niepełne lub brak inventory któregokolwiek wybranego modelu. Można wykonać skan i zapisywać etykiety w szkicu, ale końcowe kopiowanie jest zablokowane. Nie ma automatycznego uznawania takiego zbioru za niezależny.

Zakres inventory to udokumentowane datasety treningowe projektu. Nie poświadcza ono nieznanego korpusu pretrainingu YOLO. Dodatkowy dataset wcześniejszego etapu fine-tuningu bez dostępnego inventory powoduje status `partial` i blokadę końcowego kopiowania.

Nowy eksport w `start4` zamieszcza `training_source_hashes.json` obok manifestu pojedynczego modelu. Nowe snapshoty treningowe zachowują listę źródeł. Dla historycznych runów rekonstrukcja jest dopuszczalna tylko z zamrożonego snapshotu, po sprawdzeniu zgodności fingerprintów przed i po odczycie. Sam fingerprint policzony dopiero podczas eksportu nie stanowi dowodu historycznego. Żadna migracja wcześniejszych historii nie jest wykonywana.

## Output i odporność na przerwanie

```text
output/
  DAY/                       # kopie z unikalnymi nazwami, bez nadpisywania
  NIGHT/
  sorting_session.json       # niezmienny wynik skanu, pakiety + SHA i filtry
  sorting_draft.json         # etykiety, pozycja, koszyki, historia i zapis kopii
  sorting_manifest.json      # audit ostatniego kopiowania + historia zdarzeń
  sorting_manifest.csv       # wszystkie ścieżki, etykiety i stan ich eksportu
  eval_sorter.log             # błędy i pełne tracebacki
  .sorter.lock                # blokada przed równoczesnym otwarciem outputu
```

JSON i CSV są zapisywane przez plik tymczasowy i `replace`. Szkic ma własny plik i zapis w tle; przewijanie nie przepisuje całego skanu ani CSV. Status **Szkic zapisany** potwierdza zapis bieżącej wersji. Podczas kopiowania może istnieć `.sorter-copy-v2.json`. Po awarii Resume odtwarza szkic, ale nie wykonuje operacji na obrazach: dopiero ponowne **Wykonaj kopiowanie** kończy przerwane operacje. Stan częściowego kopiowania jest oznaczany jako `interrupted`. Awaria przed zapisaniem dziennika może pozostawić `.sorter-*.tmp`; taki plik nie jest częścią wyeksportowanego zbioru. Puste katalogi koszyków mogą pozostać po usunięciu ich kopii.

Decyzje w manifeście v2: `unlabeled`, `labeled`, `excluded_model_overlap`, `duplicate_candidate`, `unreadable`. Pola CSV: `source_path`, `source_relative_path`, `candidate_sha256`, `decision`, `bucket_name`, `output_path`, `timestamp`, `overlap_split`, `overlap_package_ids`, `overlap_model_ids`, `overlap_roles`, `exported_bucket`, `export_status`. Etykieta i faktycznie wyeksportowany koszyk są osobnymi polami. Listy są zapisane jako JSON w polach CSV. Daty mają strefę UTC. Bieżący szkic jest źródłem prawdy w czasie etykietowania; manifesty powstają podczas skanu i wykonywania kopiowania.

Sesje v1 bez niedokończonych operacji plikowych są odczytywane z zachowaniem istniejących kopii i etykiet oraz z kopią starego stanu w `sorting_session.v1.backup.json`. Wcześniej odrzucone obrazy wracają jako nieoznaczone. Jeśli v1 ma przerwane kopiowanie/Undo, należy najpierw dokończyć tę operację w wersji 1.0. Skan nowych sesji i zmiany szkicu nie modyfikują danych treningowych.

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
3. Dla tej próby jednej roli przygotuj kontrakt `single_stage` z rzeczywistym ID i SHA inventory modelu. Wczytaj kontrakt i model, wybierz katalog kandydatów i pusty output. Pozostaw zaznaczone train/val/test. Dla eksperymentu całego potoku wymagany jest kontrakt `alpr_pipeline` obejmujący MT, MZ i rodziców.
4. Utwórz DAY/NIGHT i uruchom skan. Oczekiwane: 4 obrazy, 1 overlap, 1 duplikat, pula 2 dopuszczonych zdjęć.
5. Nadaj pierwszemu DAY i drugiemu NIGHT. Przewijaj w obie strony strzałkami i rolką. Oba obrazy pozostają dostępne z właściwymi badge’ami; w output jeszcze nie ma kopii obrazów.
6. Użyj R na jednym zdjęciu i Ctrl+Z, aby przywrócić etykietę. Zamknij aplikację przed kopiowaniem i wznów: etykiety i bieżąca pozycja muszą zostać odtworzone.
7. Kliknij **Wykonaj kopiowanie**. Oczekiwane: DAY=1 i NIGHT=1, źródła bez zmian, wszystkie 4 ścieżki w CSV/JSON. Drugie kliknięcie nie może tworzyć dodatkowych kopii.
8. Usuń etykietę z jednego zdjęcia. Jego poprzednia kopia pozostaje do momentu ponownego CTA; po nim zostaje tylko kopia nadal oznaczonego zdjęcia. Nieoznaczony obraz pozostaje dostępny w szkicu.

Lokalne artefakty testów znajdują się w ignorowanym `acceptance_output` i nie są publikowane w repozytorium. Własny zestaw próbny przygotuj według powyższych kroków; szczegóły wykonanej walidacji opisuje [RAPORT_WDROZENIA.md](RAPORT_WDROZENIA.md).

## Testy automatyczne

```powershell
python -m pip install -r requirements-dev.txt
python -m pytest tests -q --basetemp=.pt_manual_check
```

`--basetemp` wskazuje katalog przeznaczony wyłącznie na dane tymczasowe testów. Testy GUI wymagają działającego Tk i sesji graficznej Windows.

## Architektura

- `alpr_eval_sorter/packages.py`: czytnik ZIP, walidacja integralności, inventory i unia źródłowych SHA.
- `alpr_eval_sorter/experiment.py`: kontrakt pełnego eksperymentu i bramka niezależności przed kopiowaniem.
- `alpr_eval_sorter/core.py`: dotychczasowy silnik v1, wspólny skan i sprawdzanie własności kopii; zachowany dla zgodności starszych narzędzi i testów.
- `alpr_eval_sorter/session.py`: aktualny workflow v2 — cała dopuszczona pula, etykiety, Undo, import v1 oraz jawne kopiowanie i jego odzyskiwanie.
- `alpr_eval_sorter/draft.py`: łączenie szybkich zmian szkicu i atomowy zapis w osobnym wątku.
- `alpr_eval_sorter/preview.py`: ograniczony cache podglądów, wczytywanie sąsiadów i priorytet ostatnio wybranego obrazu.
- `alpr_eval_sorter/ui.py`: Tkinter, duży podgląd, badge, strzałki/rolka, skróty i CTA kopiowania.
- W `start4`: `training/source_inventory.py` buduje inventory; `model_provenance.py` zamraża je w snapshotach; `mobile_model_exporter.py` zapisuje i weryfikuje sidecar. Runtime modeli, Android oraz workflow PZ2/PZ3/GT pozostają poza zakresem zmian.
