# Снапшот данных «Модельная электрика»

`vendor/data.py` — дословная копия `tools/data.py` из репозитория
[volokitin9-stack/Model_Electric](https://github.com/volokitin9-stack/Model_Electric),
зафиксированная на коммите:

```
2cfa016a410932404b8ba6354bd41b58bedbb4ad
"Add specs for drawings 7-12 (Chevrolet Niva, Granta Universal, Largus, Legend, Niva Travel Luxe)"
```

Снято 2026-12-06. Файл скопирован без единого изменения (см. `diff` в истории коммитов
этой папки) — это зафиксированный снапшот, а не живая зависимость от стороннего
репозитория: приложение и импортёр никогда не обращаются к Model_Electric по сети.

Если в Model_Electric появятся новые чертежи (13+) или правки существующих, повторный
импорт — это:

1. скопировать актуальный `tools/data.py` поверх `vendor/data.py` (тем же способом,
   `diff` в PR покажет ровно то, что изменилось в источнике);
2. перегенерировать `snapshot.json`: `python3 scripts/harness_import/extract_snapshot.py`;
3. прогнать импортёр в `--dry-run`, проверить отчёт, затем `--apply` (см.
   `docs/HARNESS_DATA_MODEL.md`) — импорт идемпотентен и обновляет только то, что
   реально изменилось, не создавая дублей.

`vendor/data.py` — часть истории репозитория, отдельно от `snapshot.json`, именно
чтобы при обновлении источника PR показывал содержательный diff самих инженерных
данных, а не только пересчитанный JSON.
