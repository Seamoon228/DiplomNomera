# Fuel Type Resolver — документация REST API

HTTP API для получения типа топлива по госномеру с кэшем в SQLite и опциональным парсингом [Автокод](https://avtocod.ru/proverkaavto).

**Важно:** API **не выполняет OCR** с изображения. Клиент передаёт уже распознанный номер (`plate_raw`). Распознавание с фото — через `run.py` (watcher) или вашу камеру/модуль OCR.

---

## Содержание

1. [Запуск](#запуск)
2. [Базовый URL и форматы](#базовый-url-и-форматы)
3. [Аутентификация](#аутентификация)
4. [Модели данных](#модели-данных)
5. [Эндпоинты](#эндпоинты)
6. [Кэш и перепроверка](#кэш-и-перепроверка)
7. [Коды ошибок](#коды-ошибок)
8. [Примеры (curl)](#примеры-curl)
9. [Интеграция с watcher](#интеграция-с-watcher)
10. [OpenAPI / Swagger](#openapi--swagger)

---

## Запуск

### Вариант A — через консоль `run.py`

1. Запустите `python run.py`
2. В меню выберите **4) Start API (Swagger)**
3. Порт по умолчанию: **8000**

API работает в **отдельном процессе** (`uvicorn`), watcher — в том же `run.py`.

### Вариант B — напрямую uvicorn

```bash
cd DIPLOM_NOMERA_c
.venv\Scripts\activate
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Перед первым парсингом Автокода:

```bash
python -m playwright install chrome
```

Настройки — файл `.env` (см. `.env.example`).

---

## Базовый URL и форматы

| Параметр | Значение |
|----------|----------|
| Base URL | `http://127.0.0.1:8000` |
| Content-Type (запросы с телом) | `application/json` |
| Кодировка | UTF-8 |
| Даты в ответах | ISO 8601 (`2026-05-20T12:00:00+00:00`) |

Номер в path-параметрах (`/vehicle/{plate}`) передавайте **URL-encoded** (кириллица → `%D0%9C...`).

---

## Аутентификация

В текущей версии (MVP) **аутентификации нет**. API предполагается на localhost или в доверенной сети.

Для продакшена рекомендуется reverse proxy (nginx) + API key / JWT (не реализовано в MVP).

---

## Модели данных

### `FuelType` — тип топлива

| Значение | Описание |
|----------|----------|
| `gasoline` | Бензин |
| `diesel` | Дизель |
| `hybrid` | Гибрид |
| `electric` | Электро |
| `unknown` | Не определён / не найден на источнике |

### `CheckStatus` — статус проверки

| Значение | Описание |
|----------|----------|
| `ok` | Топливо успешно определено (`fuel_type` ≠ `unknown`) |
| `not_found` | Страница/карточка без типа двигателя или капча не пройдена |
| `error` | Таймаут, блокировка, сбой Playwright |

### `source` — источник данных в кэше

| Значение | Описание |
|----------|----------|
| `avtocod` | Парсинг Автокода |
| `manual` | Ручное обновление через API |

### Нормализация номера

Все номера приводятся функцией `normalize_plate`:

- trim, верхний регистр;
- латинские «похожие» буквы → кириллица (`A`→`А`, `O`→`О`, …);
- удаляются пробелы, дефисы и прочие символы.

Примеры:

| `plate_raw` | После нормализации |
|-------------|-------------------|
| `м607ус159` | `М607УС159` |
| `O123PT98` | `О123РТ98` (латиница → кириллица) |

Минимальная длина нормализованного номера для API: **6 символов**.

---

## Эндпоинты

### `GET /health`

Проверка доступности сервиса.

**Ответ `200 OK`**

```json
{
  "status": "ok",
  "time": "2026-05-20T12:49:44.123456"
}
```

---

### `POST /recognize-event`

**Основной метод интеграции.** Регистрирует событие распознавания номера, возвращает тип топлива.

Логика:

1. Нормализация `plate_raw`
2. Поиск в таблице `vehicles` (кэш)
3. Если записи нет, устарела или `force_refresh=true` — парсинг Автокода (Playwright)
4. Обновление `vehicles`
5. Запись в `recognition_events`
6. Ответ клиенту

#### Тело запроса (`RecognizeEventIn`)

| Поле | Тип | Обязательное | По умолчанию | Описание |
|------|-----|--------------|--------------|----------|
| `plate_raw` | string | да | — | Номер как пришёл с OCR/камеры (3–20 символов) |
| `confidence` | float \| null | нет | `null` | Уверенность OCR (0–1), только для журнала |
| `camera_id` | string \| null | нет | `null` | Идентификатор камеры/поста |
| `image_path` | string \| null | нет | `null` | Путь к файлу (метаданные, API файл не читает) |
| `force_refresh` | boolean | нет | `false` | Игнорировать свежий кэш и снова идти на Автокод |

#### Пример запроса

```json
{
  "plate_raw": "М607УС159",
  "confidence": 0.94,
  "camera_id": "gate-north-1",
  "image_path": "D:/captures/2026-05-20/frame_001.jpg",
  "force_refresh": false
}
```

#### Ответ `200 OK` (`LookupResult`)

| Поле | Тип | Описание |
|------|-----|----------|
| `plate` | string | Нормализованный номер |
| `fuel_type` | FuelType | Тип топлива |
| `check_status` | CheckStatus | Статус проверки |
| `source` | string | `avtocod` или `manual` |
| `from_cache` | boolean | `true` — ответ из БД без нового парсинга |
| `last_checked_at` | datetime \| null | Когда последний раз проверяли источник |
| `next_recheck_at` | datetime \| null | Когда снова имеет смысл перепроверять |
| `raw_payload` | object \| null | Служебные данные парсера (URL, hint, captcha_retries, …) |

#### Пример ответа (успех, с парсинга)

```json
{
  "plate": "М607УС159",
  "fuel_type": "diesel",
  "check_status": "ok",
  "source": "avtocod",
  "from_cache": false,
  "last_checked_at": "2026-05-20T12:50:01.123456+00:00",
  "next_recheck_at": "2026-06-19T12:50:01.123456+00:00",
  "raw_payload": {
    "url": "https://avtocod.ru/proverkaavto/%D0%9C607%D0%A3%D0%A1159",
    "provider": "playwright",
    "vehicle_page": true,
    "hint": "Fuel type from page text/DOM snippet."
  }
}
```

#### Пример ответа (из кэша)

```json
{
  "plate": "М607УС159",
  "fuel_type": "diesel",
  "check_status": "ok",
  "source": "avtocod",
  "from_cache": true,
  "last_checked_at": "2026-05-20T12:50:01.123456+00:00",
  "next_recheck_at": "2026-06-19T12:50:01.123456+00:00",
  "raw_payload": { "...": "..." }
}
```

#### Ошибки

| HTTP | Причина |
|------|---------|
| `400` | Номер после нормализации короче 6 символов |
| `422` | Невалидное тело (Pydantic validation) |

**Время ответа:** при промахе кэша — до ~90 с (Playwright + возможная капча 10 с + 20 с). Из кэша — миллисекунды.

---

### `GET /vehicle/{plate}`

Только чтение кэша **без** нового парсинга и **без** записи в `recognition_events`.

#### Path

| Параметр | Описание |
|----------|----------|
| `plate` | Номер (будет нормализован) |

Пример: `GET /vehicle/%D0%9C607%D0%A3%D0%A1159`

#### Ответ `200 OK` (`VehicleOut`)

| Поле | Тип | Описание |
|------|-----|----------|
| `plate` | string | Номер |
| `fuel_type` | FuelType | Тип топлива |
| `source` | string | Источник |
| `check_status` | CheckStatus | Статус |
| `last_checked_at` | datetime \| null | Последняя проверка |
| `next_recheck_at` | datetime \| null | Следующая перепроверка |
| `raw_payload` | string \| null | JSON-строка из БД (не объект) |

> **Отличие от `LookupResult`:** здесь `raw_payload` — **строка** (как хранится в SQLite), в `recognize-event` — распарсенный **object**.

#### Ошибки

| HTTP | Причина |
|------|---------|
| `404` | Номера нет в `vehicles` |

---

### `POST /recheck/run_due`

Пакетная перепроверка номеров, у которых `next_recheck_at` ≤ текущее время (UTC).

Используется вручную или планировщиком внутри API (cron).

#### Query-параметры

| Параметр | Тип | По умолчанию | Описание |
|----------|-----|--------------|----------|
| `limit` | integer | `100` | Максимум номеров за один вызов |

Пример: `POST /recheck/run_due?limit=50`

#### Ответ `200 OK`

```json
{
  "processed": 12
}
```

`processed` — сколько номеров обработано (каждый через `lookup_vehicle` без `force_refresh`).

---

### `POST /vehicle/{plate}/manual-fuel`

Ручная установка типа топлива (обход парсера). Полезно при ошибках капчи или для тестов.

#### Path

| Параметр | Описание |
|----------|----------|
| `plate` | Номер |

#### Тело запроса (`ManualFuelUpdateIn`)

| Поле | Тип | Обязательное | Описание |
|------|-----|--------------|----------|
| `fuel_type` | FuelType | да | Новое значение |

```json
{
  "fuel_type": "gasoline"
}
```

#### Ответ `200 OK` (`VehicleOut`)

Запись в `vehicles` с `source=manual`, `check_status=ok`, `next_recheck_at` = сейчас + 30 дней.

#### Ошибки

| HTTP | Причина |
|------|---------|
| `400` | Номер короче 6 символов после нормализации |
| `422` | Невалидный `fuel_type` |
| `500` | Сбой записи в БД |

---

## Кэш и перепроверка

### Таблица `vehicles`

Одна строка на нормализованный номер: топливо, статус, даты, сырой ответ парсера.

### Таблица `recognition_events`

Журнал каждого вызова `POST /recognize-event` (и аналогичных событий из watcher): сырой номер, камера, путь к фото, что вернули клиенту.

### Когда используется кэш (`from_cache: true`)

`LookupService` **не** ходит на Автокод, если одновременно:

- `force_refresh = false`
- запись есть в `vehicles`
- `next_recheck_at` ещё не наступил
- и выполняется одно из:
  - `check_status == "ok"` и `fuel_type != "unknown"`
  - `check_status == "not_found"`
  - `check_status == "error"`

### TTL перепроверки (из `.env`)

| Условие | Переменная | По умолчанию |
|---------|------------|--------------|
| Успех (`ok`, топливо известно) | `TTL_OK_DAYS` | 30 дней |
| `unknown` или `not_found` | `TTL_UNKNOWN_DAYS` | 7 дней |
| `error` (таймаут, сбой) | `TTL_ERROR_DAYS` | 1 день |

### Планировщик в процессе API

При старте `app.main:app` регистрируется cron-задача (`RECHECK_CRON`, по умолчанию `0 3 * * *` UTC) — ежедневно вызывает `refresh_due(limit=500)`.

---

## Коды ошибок

| HTTP | Типичная причина | Что делать клиенту |
|------|------------------|-------------------|
| `400` | Плохой номер | Проверить OCR / `plate_raw` |
| `404` | Нет в кэше (`GET /vehicle`) | Сначала `POST /recognize-event` |
| `422` | Схема JSON | Исправить тело запроса |
| `500` | Внутренняя ошибка БД | Повторить позже |

Тело ошибки FastAPI (пример):

```json
{
  "detail": "Could not normalize plate"
}
```

---

## Примеры (curl)

### Health

```bash
curl -s http://127.0.0.1:8000/health
```

### Распознавание / lookup

```bash
curl -s -X POST http://127.0.0.1:8000/recognize-event ^
  -H "Content-Type: application/json" ^
  -d "{\"plate_raw\":\"Х617СН124\",\"camera_id\":\"cam-1\",\"force_refresh\":false}"
```

PowerShell:

```powershell
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/recognize-event" `
  -ContentType "application/json" `
  -Body (@{ plate_raw = "Х617СН124"; camera_id = "cam-1" } | ConvertTo-Json)
```

### Принудительное обновление с Автокода

```bash
curl -s -X POST http://127.0.0.1:8000/recognize-event ^
  -H "Content-Type: application/json" ^
  -d "{\"plate_raw\":\"О123РТ98\",\"force_refresh\":true}"
```

### Только кэш

```bash
curl -s "http://127.0.0.1:8000/vehicle/%D0%9E123%D0%A0%D0%A298"
```

### Ручная правка топлива

```bash
curl -s -X POST "http://127.0.0.1:8000/vehicle/%D0%9C607%D0%A3%D0%A159/manual-fuel" ^
  -H "Content-Type: application/json" ^
  -d "{\"fuel_type\":\"diesel\"}"
```

### Дозапуск перепроверки

```bash
curl -s -X POST "http://127.0.0.1:8000/recheck/run_due?limit=20"
```

---

## Интеграция с watcher

| Компонент | OCR | API | БД | Playwright |
|-----------|-----|-----|-----|------------|
| `run.py` watcher | да | нет | да | да (свой процесс) |
| REST API | нет | да | да | да (процесс uvicorn) |

Оба пишут в **одну** `data/app.db`. Типичная схема:

```
Камера → OCR (у вас) → POST /recognize-event → ответ fuel_type
```

Либо без API:

```
Камера → сохранение в inbox → run.py watcher → OCR + Автокод
```

**Не запускайте два активных парсинга Автокода одновременно** на одном профиле `data/pw-profile` (watcher + API) — возможны конфликты Chrome и капча.

---

## OpenAPI / Swagger

Интерактивная документация (автогенерация из FastAPI):

| URL | Описание |
|-----|----------|
| http://127.0.0.1:8000/docs | Swagger UI |
| http://127.0.0.1:8000/redoc | ReDoc |
| http://127.0.0.1:8000/openapi.json | Схема OpenAPI 3 |

---

## Переменные окружения, влияющие на API

| Переменная | Описание |
|------------|----------|
| `DATABASE_URL` | SQLite, по умолчанию `sqlite:///./data/app.db` |
| `AVTOCOD_BASE_URL` | База URL карточки авто |
| `PARSER_USE_PLAYWRIGHT` | `true` / `false` |
| `PARSER_TIMEOUT_SECONDS` | Таймауты парсера |
| `PARSER_PLAYWRIGHT_*` | Chrome, ожидания, профиль |
| `TTL_OK_DAYS`, `TTL_UNKNOWN_DAYS`, `TTL_ERROR_DAYS` | Политика кэша |
| `RECHECK_CRON` | Cron перепроверки в процессе API |

---

## Рекомендуемый порядок вызовов для нового клиента

1. `GET /health` — сервер жив
2. `POST /recognize-event` — первичная загрузка номера в кэш
3. Повторные запросы с `force_refresh: false` — быстрый ответ из кэша
4. `GET /vehicle/{plate}` — лёгкая проверка без журнала событий
5. При капче / сбое — `POST .../manual-fuel` или `force_refresh: true` позже

---

## Версия

Документация соответствует коду в репозитории `DIPLOM_NOMERA_c` (MVP, FastAPI + SQLite + Playwright).
