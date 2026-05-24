# Определение типа топлива по госномеру (диплом / АЗС)

Сервис для работников АЗС: по фото номера определяется госномер (OCR), по номеру — тип топлива (бензин, дизель и т.д.) с сайта Автокод. Результаты кэшируются в SQLite, повторный запрос к сайту только когда запись устарела.

## Что умеет

1. **GUI** (`run_gui.py`) — экран колонок АЗС, отладка с прикреплением фото, админка (БД, TTL), журнал в реальном времени.
2. **Консоль** (`run.py`) — меню: watcher папки, API, selftest OCR, GUI.
3. **REST API** (`app/main.py`) — интеграция с камерой/OCR без встроенного распознавания в API.
4. **Watcher** — кладёте фото в `data/inbox`, обработка автоматически.

## Схема работы

1. Получить номер (OCR или клиент передаёт готовый).
2. Проверить кэш в таблице `vehicles`.
3. Если записи нет или истёк срок `next_recheck_at` — запрос к Автокоду (Playwright + Chrome).
4. Сохранить/обновить `vehicles`, записать событие в `recognition_events`.
5. Вернуть тип топлива на экран / в API.

## Быстрый старт (Windows)

### 1. Окружение

**Рекомендуем Python 3.10–3.12.** На Linux с **Python 3.13** PaddleOCR 2.7 часто не ставится — берите 3.11:

```bash
sudo apt install python3.11 python3.11-venv python3-tk
python3.11 -m venv .venv
source .venv/bin/activate
```

Windows:

```powershell
cd d:\DIPLOM_NOMERA_c
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python -m playwright install chromium
python -m playwright install chrome
```

Linux:

```bash
pip install -r requirements.txt
python -m playwright install chromium
sudo python -m playwright install-deps chromium   # при необходимости
```

Первый запуск OCR (PaddleOCR) может занять несколько минут — модели подгружаются один раз.

### 2. Настройки

```powershell
copy .env.example .env
```

Отредактируйте `.env` при необходимости. Файл `.env` в Git **не кладём**.

### 3. Запуск GUI (основной режим для АЗС)

```powershell
.venv\Scripts\python.exe run_gui.py
```

Или из меню `run.py` → пункт **8**.

- **Сервис → Отладка** — прикрепить фото к колонке.
- **Сервис → Администрирование** — БД, TTL в днях, журнал.
- **Сервис → Журнал (live)** — логи OCR, парсера, обновлений по TTL.

Другое число колонок:

```powershell
.venv\Scripts\python.exe run_gui.py --columns 8
```

### 4. База данных

При первом запуске создаются автоматически:

- `data/app.db` — пустая БД;
- `data/inbox`, `data/processed`, `data/failed`;
- каталог профиля браузера для парсинга.

Подробнее: [data/README.md](data/README.md). **БД и фото в репозиторий не коммитятся.**

## REST API

```powershell
.venv\Scripts\uvicorn app.main:app --reload --port 8000
```

Документация в браузере: <http://127.0.0.1:8000/docs>

Полное описание на русском: [docs/API.md](docs/API.md)

### Основные эндпоинты

| Метод | Путь | Назначение |
|--------|------|------------|
| GET | `/health` | Проверка живости |
| POST | `/recognize-event` | Номер от клиента → топливо + запись в БД |
| GET | `/vehicle/{plate}` | Запись из кэша |
| POST | `/recheck/run_due` | Обновить просроченные номера |

## Watcher (папка inbox)

Положите изображения в `data/inbox` (по умолчанию из `.env`).

```powershell
python -m app.cli watch
```

Одно фото вручную:

```powershell
python -m app.cli ingest "путь\к\фото.jpg"
```

Для быстрых тестов OCR можно назвать файл как номер: `А123ВС777.jpg`.

Очистить БД (отладка):

```powershell
python -m app.cli clear-db
```

## Срок актуальности записей (TTL)

После успешной проверки на сайте в БД ставится `next_recheck_at`:

| Статус | По умолчанию |
|--------|----------------|
| Успех (`ok`, топливо известно) | 30 дней |
| Неизвестно / не найдено | 7 дней |
| Ошибка парсинга | 1 день |

В `.env`: `TTL_OK_DAYS`, `TTL_UNKNOWN_DAYS`, `TTL_ERROR_DAYS`.

В GUI (админка) можно сохранить свои значения в `data/gui_settings.json`. Фоновый опрос просроченных номеров в GUI — каждые N секунд (настраивается в админке).

Плановый пересчёт по cron (UTC) при запуске API: `RECHECK_CRON` (по умолчанию `0 3 * * *`).

## Клонирование с GitHub

```powershell
git clone https://github.com/Seamoon228/DiplomNomera.git
cd DiplomNomera
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python -m playwright install chrome
copy .env.example .env
.venv\Scripts\python.exe run_gui.py
```

**Не переносим через git:** `data/app.db`, фото, `data/pw-profile*`, `.env`. На новой машине БД пустая, создаётся сама.

## Парсер Автокод

Используется Playwright (канал Chrome, профиль в `data/pw-profile`). При капче страница ждёт редирект; в логах метки `[CAPTCHA]`, `[RECHECK]`.

Если страницы грузятся долго, в `.env`:

```env
PARSER_ATTEMPTS=1
PARSER_PLAYWRIGHT_WAIT_MS=15000
PARSER_PLAYWRIGHT_EXTRA_WAIT_MS=12000
```

Не запускайте одновременно **GUI/watcher** и отдельный процесс с тем же профилем Chrome — один профиль на одну программу.

## Selftest OCR

Проверка распознавания по именам файлов в `data/processed`, `data/failed`, `data/inbox`:

```powershell
python run.py
```

Пункт **7**, или:

```powershell
python tools/selftest_ocr_by_filename.py
```

## Структура проекта

```
app/           — OCR, парсер, БД, API, GUI
data/          — БД, фото, профиль браузера (локально)
docs/API.md    — документация API
run_gui.py     — GUI оператора АЗС
run.py         — консольное меню
requirements.txt
```
