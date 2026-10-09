# Kontrakt niezależności eksperymentu

Kompletne inventory jednego pakietu nie oznacza kompletności eksperymentu. Dotychczasowy skan E-MZ-DN-01 obejmował tylko MZ, dlatego nie odrzucił scen z MT.

Nowy przebieg: określ pełną listę planowanych modeli i rodziców w kontrakcie eksperymentu, załaduj go przyciskiem **Kontrakt eksperymentu…**, dodaj wymagane pakiety, pozostaw zaznaczone **train, val, test**, wykonaj nowy skan w osobnym katalogu. Etykietowanie jest dostępne także przy brakach; **Wykonaj kopiowanie** wymaga zgodności pełnego kontraktu.

Kontrakt jest odrębnym wejściem operatora/planowania eksperymentu. Program nie tworzy jego listy wymagań automatycznie z przypadkowo wybranych pakietów. Powinien powstać przed selekcją materiału. Każda zmiana planowanych modeli wymaga nowego kontraktu i skanu. `single_stage` oznacza wyłącznie jedną rolę modeli; do oceny potoku MT+MZ wymagane jest `alpr_pipeline`.

Format pliku JSON (wartości identyfikatorów i SHA trzeba pobrać z rzeczywistych manifestów, bez zgadywania):

```json
{
  "schema": "alpr.eval_independence_contract.v1",
  "experiment_id": "IDENTYFIKATOR_EKSPERYMENTU",
  "scope": "alpr_pipeline",
  "required_models": [
    {
      "model_id": "DOKLADNY_ID_MT",
      "role": "plate",
      "inventory_sha256": "SHA256_SIDECARA_TRAINING_SOURCE_HASHES_Z_MANIFESTU",
      "parent_model_ids": []
    },
    {
      "model_id": "DOKLADNY_ID_MZ",
      "role": "character",
      "inventory_sha256": "SHA256_SIDECARA_TRAINING_SOURCE_HASHES_Z_MANIFESTU",
      "parent_model_ids": []
    }
  ]
}
```

To szablon dokumentacyjny, nie gotowy kontrakt. Rzeczywiste SHA mają 64 znaki hex. Każdy fine-tune musi wskazywać rodziców przez `parent_model_ids`; wszyscy rodzice muszą wystąpić w `required_models`. Pusta lista oznacza jawnie zadeklarowany brak wcześniejszego lokalnego rodzica. Korpus pretrainingu i podobne obrazy z innym SHA nie są certyfikowane tym mechanizmem.

Kontrakt, jego SHA i zakres są zapisane w nowej sesji oraz manifeście sortowania. Przy kopiowaniu pakiety są ponownie odczytywane i porównywane ze skanem; sprawdzany jest również overlap zaznaczonych scen. Brak modelu, sprzeczne inventory, brak rodzica, zawężony filtr splitów lub zmieniony pakiet blokują zapis obrazów.

Starsze sesje bez kontraktu można przeglądać i etykietować. Nie uzyskują automatycznie statusu niezależnego zbioru i nie są po cichu przebudowywane. Historyczne kopie i selekcja EVAL396 nie są zmieniane przez tę poprawkę.
