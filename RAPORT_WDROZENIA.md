# Raport wdrożenia — 6 października 2026

## Aktualizacja 1.1 — szkic i kopiowanie na końcu

Zastąpiono kolejkę wymagającą decyzji przeglądaniem całej puli dopuszczonych obrazów. Strzałki lewo/prawo i góra/dół, rolka, przyciski oraz suwak zmieniają pozycję bez wpływu na etykiety. Klawisze 1–9 i 0 lub mysz przypisują koszyk; R usuwa etykietę, a Ctrl+Z cofa jej zmianę. Etykietowanie nie przełącza automatycznie zdjęcia. Badge na podglądzie pokazuje bieżącą etykietę.

Szkic zapisuje się atomowo w tle w `sorting_draft.json`, wraz z pozycją i historią. Pliki obrazów są kopiowane lub aktualizowane wyłącznie przez **Wykonaj kopiowanie**. Nieoznaczone zdjęcia są pomijane. Przy ponownym kopiowaniu zgodne kopie są zachowywane, a nieaktualne kopie sortera są aktualizowane z kontrolą własności i SHA. Błąd lub anulowanie pozostawia szkic i jawny stan częściowego kopiowania.

Zmiany obejmują `ui.py`, nowy silnik szkicu `session.py`, zapis `draft.py`, cache `preview.py`, wersję programu, instrukcję i testy. W `core.py` dodano ograniczone ponawianie atomowego zapisu przy przejściowej blokadzie pliku przez Windows. Dotychczasowy silnik v1 zachowano jako podstawę skanu i zgodność starszych narzędzi. Eksporter Desktop i kontrakt inventory nie były zmieniane w tej aktualizacji.

**Testy: 55 passed**, w tym wcześniejsze testy czytnika i bezpiecznych operacji v1 oraz nowe testy szkicu, braku operacji na obrazach przy etykietowaniu, swobodnej nawigacji, zapisu przy opóźnionym dysku, błędów zapisu, zmiany etykiet po eksporcie, pomijania nieoznaczonych, ponawiania kopiowania, awarii procesu, anulowania, cache i obsługi GUI. Sprawdzono też, że nie można oznaczyć nowego obrazu na podstawie nieaktualnego podglądu podczas szybkiego przewijania.

Próba GUI użyła istniejącego prawdziwego pakietu MZ oraz 34 kandydatów: jednego znanego zdjęcia, 32 nowych syntetycznych JPEG 1920×1080 i jednego duplikatu. Pula zawierała 32 zdjęcia; po wznowieniu szkicu i użyciu CTA skopiowano 2 oznaczone obrazy, a 30 nieoznaczonych pominięto. SHA wszystkich wejść pozostały bez zmian. Przy 180 przełączeniach podglądów z rozgrzanego cache zmierzono medianę **9,04 ms** i percentyl 95 **28,98 ms**. Pierwsze sześć wyświetleń trwało około 5–80 ms; wyniki dotyczą tej maszyny i tej próby, nie dowolnego dysku ani rozdzielczości.

Układ sprawdzono w oknach 1180×830 i 900×650. Lokalny dowód próby: `acceptance_output/draft_v2_20261006_165618/result.json`; obraz po ustabilizowaniu mniejszego okna: `04_minimum_settled.png`. Log końcowych testów: `draft_tests_final.log`. Te artefakty pozostają poza repozytorium publicznym.

## Pierwsze wdrożenie 1.0 — zapis historyczny

Główny katalog menedżera podczas wdrożenia to `C:\Users\48572\Desktop\dyplom\menadzer_obrazow`, zgodnie z korektą użytkownika. Jest to osobny projekt Git na gałęzi `main`. Kopiowanie z poprzedniej lokalizacji zweryfikowano przez porównanie SHA-256 wszystkich 783 plików. Historyczne raporty testów zachowują pierwotne ścieżki; dane użytkownika nie były migrowane ani nadpisywane.

Rozszerzenie istniejącego eksportera jest w `C:\Users\48572\Desktop\dyplom\start4`, gałąź `funkcja/az-crop-registry`, HEAD przed i po pracy: `5551d8ed964aa5e89cf9d53791666da022553b90`. Przed zmianami sprawdzono status i HEAD; zastane nieśledzone skrypty, raporty i inne pliki użytkownika pozostawiono poza zakresem pracy.

## Zmienione i nowe pliki

W `start4` zmodyfikowano:

- `auto_annotation_tool/exporters/mobile_model_exporter.py` — zapis i walidacja sidecara, usuwanie pełnych list ze zduplikowanych metadanych manifestu.
- `auto_annotation_tool/training/model_provenance.py` — zachowanie inventory w nowych snapshotach.

Dodano:

- `auto_annotation_tool/training/source_inventory.py` — źródła MZ/MT/MP, split membership, deduplikacja scen, artefakty, braki, kontrolowana rekonstrukcja historycznego snapshotu.
- `tests/test_training_source_inventory.py` — 16 przypadków testowych.

Nowy projekt menedżera zawiera:

- `alpr_eval_sorter/__init__.py`, `packages.py`, `core.py`, `ui.py`;
- `run_eval_sorter.py`, `Uruchom_sortownie.bat`;
- `requirements.txt`, `requirements-dev.txt`, `pytest.ini`, `.gitignore`, `.gitattributes`;
- `tests/conftest.py`, `test_packages.py`, `test_core.py`, `test_recovery.py`, `test_ui.py`;
- `schema/training_source_hashes.schema.json`;
- `README.md`, `RAPORT_WDROZENIA.md`;
- `integration/start4_training_source_inventory.patch` — przenośny diff czterech wymienionych plików Desktop. Zmiany są już zastosowane w bieżącym `start4`; patch służy przeglądowi lub przeniesieniu na zgodną bazę, nie ponownemu nakładaniu tutaj.

Artefakty testów i logi są w ignorowanym `acceptance_output/`. Nie stanowią danych ewaluacyjnych do eksperymentu naukowego.

## Architektura i schemat

Czytnik pakietów jest oddzielony od rdzenia operacji na plikach i od GUI Tkinter. Aplikacja wymaga wyłącznie Pillow oraz standardowej biblioteki Pythona/Tk. Skan, odczyt pakietów, kopiowanie i zapis stanu działają poza głównym wątkiem GUI. Operator podejmuje wszystkie decyzje o kubełkach; aplikacja nie uruchamia modeli.

Specyfikacja danych, reguły ich interpretacji i przykładowe JSON-y: [README](README.md#schemat-sidecara). Dokładny JSON Schema: [training_source_hashes.schema.json](schema/training_source_hashes.schema.json).

Nowa lista source SHA jest utrwalana w snapshotach bez zmiany istniejącej tożsamości datasetu. Historyczny run może otrzymać inventory tylko po potwierdzeniu zgodności istniejącego zamrożonego snapshotu z aktualnymi plikami. Nowy eksport nie przepisuje historii treningu. Deduplikowane są sceny; identyczne bajty dwóch cropów nadal dają dwa rekordy artefaktów.

Pełny pakiet ALPR zachowuje inventories wewnątrz modeli potomnych. Root zawiera dotychczasowy kompaktowy kontrakt. Stare pakiety bez sidecara nadal przechodzą walidację Desktop i są rozpoznawane przez sorter. Brak lub niekompletność inventory blokuje przydzielanie do kubełków i ma widoczny komunikat, bez deklarowania czystości zbioru.

## Walidacja automatyczna

- **Menedżer: 39 passed** — reader pojedynczego i pełnego pakietu, unia modeli/splitów, legacy, błędne SHA/ZIP, overlap, duplikaty, pliki nieczytelne, kopia/reject/undo/resume, audit CSV/JSON, nazwy Windows, zmiana źródła, ochrona zmienionej kopii, blokada współbieżnego outputu, awarie zapisu, hardlink logu i rzeczywiste okno Tk/hotkeys/liczniki.
- **Desktop: 398 passed, 7 subtests passed**, 25 plików testowych. Zakres: wszystkie `test_mobile_*`, model provenance, prepared dataset snapshot, training history/finalization, source inventory, group split, strict MZ protocol i wskazane testy proweniencji Z3/Z4 oraz preflight.
- Osobny test kończy proces przez `os._exit(9)` po utworzeniu kopii, przed zapisem decyzji. Resume odzyskuje dokładnie tę decyzję i jedną kopię; Undo usuwa ją poprawnie.
- Test dużego inventory obejmuje 20 000 SHA scen: root pełnego ALPR pozostaje poniżej 2 MiB i nie zawiera tablic SHA.
- Realny stary pakiet `ALPR_20261005_2136_MT-MZ_razem-10p7MB.alprmodel` odczytano jako `alpr.package.v1`; oba modele MT/MZ otrzymały status `unavailable`.
- W początkowym wywołaniu pytest systemowy katalog tymczasowy zwrócił odmowę dostępu. Testy uruchomiono ponownie z dedykowanym lokalnym `--basetemp`. Końcowe przebiegi nie mają błędów ani pominiętych awarii istniejących testów.

Dokładne końcowe logi pozostają lokalnie: `acceptance_output/final_validation/manager_tests.log` i `desktop_regression.log`. Repozytorium publiczne nie zawiera logów, obrazów, pakietów modeli ani wynikowych sesji.

## Akceptacja z rzeczywistym eksportem

Wykonano świeży eksport **ONNX FP32** istniejącego MZ z runu `20261005_095712`, bez trenowania i bez zastępowania konwersji atrapą. Eksporter ponownie otworzył i zwalidował pakiet. Inventory zawiera **1004 SHA scen i 1136 rekordów cropów**, `unresolved_source_count=0`. Manifest pojedynczego modelu miał **269 520 bajtów**.

Przebieg w realnym oknie Tk wykonano automatycznie przez kontrolki i zdarzenia klawiatury: dodanie pakietu, skan, wybór DAY/NIGHT, Ctrl+Z, ponowny przydział, zamknięcie i wznowienie. Zestaw próbny zawierał pełne zdjęcie znane modelowi z jego splitu train, dwa nowe obrazy syntetyczne i duplikat jednego z nich. Wynik: **1 overlap, 1 duplikat, DAY=1, NIGHT=1, kolejka=0**. Nie jest to ręczny odbiór wykonany przez użytkownika ani test Androida.

SHA przed/po potwierdziły niezmienność wszystkich czterech wejść próby, checkpointu, pliku historii oraz metadanych datasetu. Sprawdzono wizualnie podgląd i układ GUI, również przy 900×650; status, ostrzeżenie i stałe akcje pozostają widoczne.

Lokalny plik `acceptance_output/final_validation/acceptance_locations.json` wskazuje pakiet, raport JSON i zrzuty samego okna z wykonanego testu.

Nie uruchamiano treningu, OCR, klasyfikatora DAY/NIGHT ani Androida. Nie modyfikowano danych PZ2/PZ3/GT i nie korzystano z `final_test`.

## Uruchomienie i odbiór

Uruchom `Uruchom_sortownie.bat` lub `python run_eval_sorter.py` z katalogu menedżera. Instalacja zależności i pełny scenariusz testu ręcznego są w [README](README.md#test-ręczny).

Historyczny stan przed pierwszym commitem zapisano lokalnie w `acceptance_output/final_validation/git_diff_stat.txt` i `git_status.txt`. Bieżący stan i identyfikatory commitów można odczytać poleceniami `git status -sb` i `git log -1`.

Użytkownik zatwierdził commit i publikację jako nowy publiczny projekt [rszuder/menadzer_obrazow](https://github.com/rszuder/menadzer_obrazow). Pierwszy commit obejmuje samodzielną aplikację, testy, dokumentację i patch integracji. Bazowy HEAD Desktop podano powyżej; repozytorium `start4` nie jest częścią tej publikacji.
