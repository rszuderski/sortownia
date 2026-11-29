# Wybór fotografii i wiele cech — FINAL500

Nowe sesje GUI domyślnie używają wyboru wieloetykietowego. Trzy etapy to **Przygotowanie zbioru → Wybór i opis fotografii → Zapis gotowego zbioru**. Dane modeli, kontrakt i szczegółowa kontrola SHA są dostępne w **Ustawieniach zaawansowanych**. Zapis gotowego zbioru nadal wymaga pełnego potwierdzenia niezależności w istniejącym kontrakcie albo profilu lokalnym MT/MZ (B).

## Projekt przed przygotowaniem fotografii

Menu **Projekt** udost?pnia **Nowy projekt**, **Otw?rz projekt?** i **Zapisz jako?**. Ka?da zmiana konfiguracji zapisuje si? automatycznie do pliku `*.sortownia.json`; nag??wek pokazuje stan zapisu. Ostatni projekt wraca po ponownym uruchomieniu programu. Domy?lne projekty oraz wska?nik ostatniego projektu s? w `%LOCALAPPDATA%/ALPR_Sortownia` (testy mog? wskaza? osobny `ALPR_SORTER_PROJECT_HOME`).

Przed skanowaniem projekt przechowuje ustawienia i zapisane metadane modeli/wyklucze?. Po przygotowaniu wskazuje istniej?ce `sorting_session.json` i `sorting_draft.json`, bez kopiowania fotografii, rekord?w skanu ani ocen. **Zapisz jako** tworzy drugi plik projektu wskazuj?cy t? sam? sesj?; nie przenosi jej folderu. Starsz? sesj? mo?na pod??czy? przez wskazanie jej dotychczasowego folderu wynikowego.

Dla przygotowanego materia?u g??wny przycisk brzmi **Kontynuuj wyb?r**. Zapis i otwieranie projektu nie odczytuj? zdj?? ani folder?w wyklucze?. Przygotowanie, kontynuacja wyboru i ko?cowy eksport zachowuj? kontrol? ?r?de?; zmieniona lub niedost?pna sesja nie jest zast?powana nowym skanem. Brakuj?cy projekt/sesja lub konflikt zapisu maj? jawny komunikat. Przed zmian? projektu i zamkni?ciem aplikacja ko?czy zapis; przy konflikcie pliku projektu mo?na zachowa? prac? przez **Zapisz jako**.

- **Spacja** dodaje zdjęcie do wyboru lub je z niego usuwa. Nie zmienia cech.
- **1–9 i 0** niezależnie przełączają cechy sceny. Zdjęcie może mieć wiele cech albo żadnej; samo opisanie zdjęcia nie włącza go do zbioru.
- **Strzałki i rolka** zmieniają fotografię; **Ctrl+Z** cofa ostatnią zmianę wyboru lub cechy. Szkic i pozycja zapisują się automatycznie. **Wznów zapisany wybór** korzysta z tego samego folderu wynikowego.
- Domyślne cechy można zmienić w **Edytuj nazwy…**; dostępnych jest maksymalnie 10 skrótów. Liczebności cech dotyczą wybranych fotografii i mogą sumować się do liczby większej niż liczba zdjęć.
- W etapie 1 wcześniejsze zbiory dodaje się jako wykazy SHA lub foldery oryginalnych fotografii. Dla folderu zachowywany jest wykaz plików i ich SHA. Zmiana zawartości blokuje eksport do ponownej kontroli; nie usuwa zapisanych decyzji.
- W etapie 3 cel liczbowy jest edytowalny (domyślnie 500); puste pole znosi wymaganą liczbę. Cel nie zależy od nazwy cechy. Reguła **F6_NOWE=60 nie dotyczy sesji wieloetykietowych**.
- **Zapisz gotowy zbiór** kopiuje każdą wybraną fotografię raz do `fotografie/`. `sorting_manifest.json` i `sorting_manifest.csv` zawierają SHA, osobny wybór (`selected`) i listę cech (`tags`, w CSV jako tablica JSON). Cechy dotyczą całej fotografii (`tag_scope=photograph`). Zmiana cech po eksporcie aktualizuje opis bez tworzenia kolejnej kopii obrazu.

W etapie 1 nadal można wybrać **Dotychczasowe koszyki**. Stare sesje v1/v2 wznawiają się w trybie koszykowym; nie są automatycznie zamieniane na wiele cech. Ich dotychczasowe reguły są zachowane. Nie przywrócono potwierdzenia „Sprawdzone ręcznie”.

Poniżej zachowano opis wcześniejszego trybu koszykowego i wspólnych zabezpieczeń.

---

# Menedżer obrazów — sortownia zbioru ewaluacyjnego

Samodzielna aplikacja Windows/Python. Sprawdza SHA-256 obrazów względem **scen źródłowych** datasetów modeli `.alprmodel`. Dopuszczone obrazy można swobodnie przeglądać i etykietować w zapisywanym szkicu. Dopiero przycisk **Wykonaj kopiowanie** kopiuje oznaczone obrazy do koszyków; nieoznaczone są pomijane. Nie ma obowiązku odrzucania obrazów. Aplikacja nie wykonuje OCR ani klasyfikacji DAY/NIGHT.

## Uruchomienie

Wymagania: Python 3.11 lub nowszy z Tkinter oraz Pillow. Sprawdzono na Pythonie 3.12, Tk 8.6.13 i Pillow 12.1.0.

```powershell
git clone https://github.com/rszuderski/sortownia.git
Set-Location sortownia
python -m pip install -r requirements.txt
python run_eval_sorter.py
```

Jeśli repozytorium jest już pobrane, wykonaj dwa ostatnie polecenia w jego katalogu głównym.

Można też uruchomić `Uruchom_sortownie.bat` dwuklikiem. Ten launcher korzysta z `pythonw`, bez konsoli. Aplikacja nie importuje `start4`, PyTorch, OpenCV ani runtime modeli.

## Warunki kopiowania

Do końcowego kopiowania niezależnego EVAL potrzebny jest **Kontrakt eksperymentu…** z pełną listą wymaganych modeli i ich rodziców albo istniejący zweryfikowany zakres lokalny B. Kontrakt jest niezależny od wybranych pakietów. Jego format i zakresy `alpr_pipeline` / `single_stage` opisuje [KONTRAKT_NIEZALEZNOSCI.md](KONTRAKT_NIEZALEZNOSCI.md). Bez zgodnych dowodów można skanować z wykazem wykluczeń i zapisywać szkic, ale kopiowanie pozostaje zablokowane.

## Dodatkowe wykazy wykluczeń — F6

W zakładce **Przygotowanie** przycisk **Dodaj wykaz wykluczeń...** przyjmuje wiele plików. Są one dodatkiem do kontroli modeli i splitów, a nie zamiennikiem dowodów niezależności od treningu. Import, skanowanie i etykietowanie działają również bez `.alprmodel`. SHA występujące w kilku wykazach jest liczone raz.

Obsługiwane formaty:

- Manifest Sortowni `alpr.eval_sorting_manifest.v1/v2`: SHA fotografii z `records[].candidate_sha256`, wyłącznie rekordy zapisanych kopii. W rzeczywistym manifeście F5A odczytywane jest **40 unikalnych SHA**. Kandydaci tylko przeskanowani, ale nieskopiowani, nie są uznawani za wcześniejszy wykorzystany materiał.
- Inventory `alpr.training_source_hashes.v1`: tylko `source_scene_hashes[].sha256`; `artifact_hashes` nie jest wykazem pełnych fotografii.
- Mapowanie `alpr.f5a.a2.mapping.v1`: `exposures[].photo_sha256`, z usunięciem powtórzeń.
- Referencja fotografii `alpr.photo_reference.v3`: `images` i `source_file_sha256`, z kontrolą identyfikatora `img-sha256-<SHA>`.
- JSON: lista SHA albo jawna lista `images`, `photos` lub `source_scene_hashes`. Rekordy mogą zawierać `candidate_sha256`, `image_sha256`, `photo_sha256`, `source_image_sha256`, `source_file_sha256` lub identyfikator `img-sha256-<SHA>`. Pole `sha256` jest akceptowane wyłącznie w rekordzie listy fotografii. Nie skanujemy dowolnych pól zagnieżdżonego JSON.
- CSV UTF-8: te same kolumny SHA/identyfikatora, również pojedyncza kolumna `sha256` lub `SHA-256`; separator przecinek, średnik albo tabulator.
- TXT UTF-8: jeden pełny SHA-256 na wiersz. Puste wiersze i komentarze rozpoczynające się od `#` są pomijane.

Błędny SHA, sprzeczność identyfikatora z SHA, nieznany schemat lub brak fotografii odrzuca cały import. SHA manifestu, modelu i archiwum nie jest pobierany jako SHA zdjęcia. Osobny `file_sha256` identyfikuje dokładne bajty załadowanego wykazu.

### Krótki przebieg F6

1. Dodaj manifest F5A: `C:/Users/48572/Desktop/ALPR_EKSPERYMENTY/F5A-ROI-A12-01/01_materialy/02_MATERIAL_ZATWIERDZONY/sorting_manifest.json`. Sprawdź licznik 40 SHA. Pozostaw wymagane modele/kontrakt lub dotychczasowy zweryfikowany zakres lokalny, jeżeli ma być dostępne końcowe kopiowanie.
2. Wskaż kandydatów `C:/Users/48572/Desktop/dyplom/testowe_O/testowe/rozne` i istniejący katalog wyjściowy `C:/Users/48572/Desktop/ALPR_EKSPERYMENTY/E-FINAL-ALPR-01/01_materialy`. Jeśli output ma już sesję, użyj Wznów zamiast nadpisywania. Nie wybieraj folderu źródeł ani istniejącego GT jako outputu.
3. W istniejącej liście koszyków pozostaw jeden koszyk **F6_NOWE**; usuń puste DAY/NIGHT i dodaj własny koszyk. Nie ma klasyfikowania pory dnia.
4. Kliknij **Skanuj**. Liczniki to **Znaleziono / Wykluczono / Dostępne / Wybrano K/60**. Liczba trafień może być mniejsza niż 40, jeśli części fotografii F5A nie ma wśród kandydatów.
5. Wybierz ręcznie 60 dopuszczonych zdjęć i użyj **Wykonaj kopiowanie**. Nazwa F6_NOWE przy aktywnych wykazach wymaga dokładnie 60 dopuszczonych zdjęć i braku etykiet innych koszyków. Nie ma dodatkowego zatwierdzania klasyfikacji.

**Wykluczone…** pokazuje powód dla każdego niedopuszczonego pliku: wykaz, inventory modelu, duplikat SHA lub błąd integralności. Obrazu z wykazu nie można oznaczyć ani skopiować. Obrazy o tych samych nazwach pozostają identyfikowane po źródłowej ścieżce i SHA.

Wykazy i ich SHA są zapisane w sesji oraz szkicu. Po zmianie pliku blokowane jest kopiowanie; przycisk Skanuj w aktywnej sesji służy jako **Sprawdź wykazy ponownie**. Etykiety i historia nie są usuwane. Jeżeli już oznaczone zdjęcie zostało nowo wykluczone, zachowana etykieta jest widoczna w **Wykluczone…**; można ją tam świadomie usunąć i wybrać inne zdjęcie. Ponowne sprawdzenie nie kopiuje fotografii.

Przed kopiowaniem ponownie kontrolowane są bajty wykazów, SHA źródeł, duplikaty, wykluczenia oraz dotychczasowa bramka modeli. Wynikowy manifest zawiera listę `selected_image_sha256`, identyfikację wykazów i przyczyny wykluczeń. Brak inventory nadal oznacza niepotwierdzoną niezależność od treningu i blokadę końcowego kopiowania. Kontrola SHA nie dowodzi braku podobieństwa wizualnego ani rozłączności z nieznanym pretrainingiem.

## Standardowy przebieg Sortowni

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

## Uzupełnienie modeli w rozpoczętej sesji

W zakładce **Przygotowanie** przycisk **Uzupełnij modele i kontrakt...** pozwala dodać
brakujące pakiety i kontrakt bez rozpoczynania selekcji od nowa. Anulowanie pierwszego
wyboru pozwala wskazać sam kontrakt; anulowanie wyboru kontraktu zachowuje obecny.
Anulowanie obu okien niczego nie zmienia. Po aktualizacji kodu zapisz i zamknij
dotychczasową aplikację, uruchom `Uruchom_sortownie.bat` i wznów ten sam output.

Przed kontrolą program zapisuje szkic i tworzy folder `session_backup_<ID>` z jego
stanem, skanem i istniejącymi manifestami. Następnie ponownie sprawdza SHA wszystkich
kandydatów, pakiety, inventory oraz wymagania istniejącego kontraktu. Nie usuwa
wykazów F5A ani etykiet. Wyniki, piny pakietów i kontraktu zapisuje atomowo w polu
`model_supplement` istniejącego `sorting_draft.json`; bazowy skan pozostaje bez zmian.

Nowo wykluczona fotografia zachowuje etykietę i historię, ale nie może być kopiowana.
Lista **Wykluczone…** pokazuje powód i umożliwia obejrzenie fotografii oraz usunięcie
jej etykiety. Undo zachowuje dawną etykietę, lecz nie usuwa wykluczenia. Niepełny
kontrakt, brakujący rodzic albo inventory nadal blokują kopiowanie. Wcześniejszych
pakietów i kontraktu nie można zastąpić słabszym zestawem tym przyciskiem.

W F6 można zachować 70 etykiet do dalszej selekcji; obowiązuje nadal **dokładnie 60
dopuszczonych zdjęć w F6_NOWE** przed użyciem **Wykonaj kopiowanie**. Uzupełnienie
modeli nigdy samo nie kopiuje zdjęć. Lokalny zakres F5A (B) i sesje z przerwanym
kopiowaniem nie są przestawiane na inny kontrakt przez tę funkcję.

## Testy automatyczne

Fotografie z twardymi dowiązaniami można odczytywać w Windows po kontroli
wszystkich nazw tego samego pliku. Alias w `final_test`, niepełna lista aliasów,
dowiązanie symboliczne lub junction blokują odczyt. Nadal obowiązują SHA,
wykluczenia MT/MZ i wcześniejszych zbiorów, wykrywanie duplikatów oraz dekodowanie.
Eksport zapisuje niezależne pliki; projekt, szkic i kopie wynikowe nie mogą być
twardymi dowiązaniami. Źródłowe dowiązania nie są modyfikowane.

`requalification.create_scan_version()` wykonuje pojedynczy skan do nowego
folderu na podstawie zapisanego projektu. Przenosi wybór, cechy i historię po
zweryfikowanych SHA oraz zachowuje kopię metadanych rodzica. Nie nadpisuje
starej sesji. Jeśli wybrane zdjęcie nie przechodzi kontroli, pozostawia jawny
raport i nie przełącza aktywnego projektu. Nie wykonuje kopiowania fotografii.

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

## Czytelne nazwy i por?wnanie wcze?niejszych zbior?w

W etapie 1 foldery i wykazy maj? domy?lnie nazw? z?o?on? z rodzica i nazwy pliku/folderu. **Zmie? nazw??** lub dwuklik pozwala nada? w?asny opis tak?e w aktywnej sesji, bez ponownego skanu. Pe?n? ?cie?k? zaznaczonego ?r?d?a mo?na skopiowa?. Nazwy s? osobnymi metadanymi szkicu, nie zmieniaj? rekord?w ani pin?w wyklucze?.

Pod tabel? s? suma liczebno?ci, unia r??nych SHA, nadmiar wpis?w (suma minus unia) i osobna liczba SHA obecnych w kilku zbiorach. Te dwa ostatnie liczniki r??ni? si? przy potr?jnych przeci?ciach.

**Por?wnaj zbiory?** otwiera macierz przeci??. Kliknij kom?rk?, potem SHA, aby zobaczy? wskazane pliki i podgl?d tylko po zgodno?ci SHA. Brak jawnej ?cie?ki pozostaje oznaczony jako ?brak ?cie?ki?. Wybierz FINAL176 jako zbi?r por?wnywany: pozosta?e tworz? odniesienie, bez samego FINAL176. Opcjonalnie uwzgl?dnij zweryfikowane ?r?d?a MT/MZ. Wykaz F4 trzeba wskaza? jawnie; niewskazany zakres pozostaje nieustalony.

**Eksportuj audyt i wykazy SHA?** zapisuje nowy podfolder z JSON/CSV oraz `sha_bez_kolizji.txt` i `sha_kolizje.txt`. Nie kopiuje fotografii i nie ??czy GT. Niepuste listy TXT mo?na wczyta? istniej?cym importerem Sortowni. Pusty wykaz ma komentarz i nie wymaga dodawania jako ?r?d?a. Zmiana ?r?d?a uniewa?nia podgl?d aktualnego audytu i blokuje jego eksport do ponownej kontroli.

Brak kolizji oznacza brak identycznych SHA wy??cznie wzgl?dem wskazanych ?r?de?. Nie dowodzi roz??czno?ci podobnych uj??, nieznanego pretrainingu ani niewskazanego F4. FINAL176 mo?e pozosta? na li?cie wyklucze? przy doborze nowych fotografii.

## Dwa podglądy i wspólny konektor USB

Uruchom Sortownię z **Narzędzia → Sortownia fotografii** w zgodnym
[ALPR Desktop](https://github.com/rszuderski/ALPR_Desktop). Projekt i szkic są
wznawiane przez istniejący mechanizm; podgląd nie wykonuje ponownego skanu puli.

Regulowane panele pokazują fotografię i rzeczywistą klatkę telefonu. Panel cech
można zwinąć bez utraty skrótów. Powiększanie, przesuwanie, 1:1 i pełny obszar
działają niezależnie. Dostępne są też geometryczne widoki TV, CameraX i wejścia MT,
korzystające ze wspólnego profilu stanowiska; nie są rzeczywistą klatką aparatu.

Kompaktowa ikona USB pokazuje stan wspólnego kontrolera Desktopu i Wyświetlarki TV.
USB ◌ oznacza połączenie bez zgodnej klatki, USB ✓ — aktualną fotografię potwierdzoną
przez SHA i QR. Kliknięcie łączy zapamiętany lub jedyny telefon; po połączeniu
otwiera menu ponowienia podglądu i rozłączenia. Szczegóły są w podpowiedzi,
a urządzenie i adb.exe w ustawieniach zaawansowanych konektora.

Wymagany jest zgodny [ALPR Android](https://github.com/rszuderski/ALPR_Android),
autoryzowane ADB i włączony **Podgląd USB** na telefonie. Bez Desktopu działa wybór
offline. Opcjonalnym START/STOP steruje Wyświetlarka; Sortownia nie tworzy silnika
sesji. Projekty, kryteria niezależności, kontrola SHA i bramka NO_GO są zachowane.
