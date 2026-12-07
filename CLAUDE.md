# CLAUDE.md

## Проект

**tg_ch_aggregator** пересылает и перепечатывает сообщения из каналов-источников в каналы-категории. Поддерживает фильтрацию, очистку текста, дедупликацию и правила уведомлений. Каналами и правилами управляет отдельный бот.

Python 3.14, aiogram для бота, Telethon для userbot, SQLAlchemy и asyncpg для PostgreSQL, Alembic для миграций и APScheduler для фоновых задач. Идентификаторы в коде на английском, пользовательские тексты на русском.

## Точки входа

- [src/main.py](src/main.py) запускает polling бота, регистрирует обработчики Telethon и управляет завершением фоновых задач. [src/clients.py](src/clients.py) создаёт клиентов.
- [Обработчики бота](src/plugins/bot/handlers/) используют [CallbackQueryRouter](src/plugins/bot/router.py) с декораторами `.page`, `.wait_input` и `.command`. Меню и кнопки находятся в [menu.py](src/plugins/bot/menu.py) и [buttons.py](src/plugins/bot/buttons.py).
- [Обработчики источников](src/plugins/user/sources_monitoring/) обрабатывают новые, отредактированные и удалённые сообщения. [AlbumCollector](src/plugins/user/utils/album_collector.py) собирает части альбома перед обработкой. [telethon_helpers.py](src/plugins/user/utils/telethon_helpers.py) содержит операции копирования, пересылки и редактирования.
- [src/db.py](src/db.py) предоставляет асинхронные сессии, [src/models.py](src/models.py) описывает схему, [alembic/versions/](alembic/versions/) содержит миграции. Изменение схемы оформляй новой ревизией Alembic.
- [src/scheduler/run.py](src/scheduler/run.py) запускает фоновые задачи, включая обработку непрочитанных сообщений. Правила уведомлений находятся в [src/alerts/](src/alerts/).

## Разработка и деплой

Команды и настройки окружения описаны в [README.md](README.md). Для полного локального запуска используй `make create-session` при первой авторизации, затем `make start`. Бот использует `TELEGRAM_BOT_TOKEN`, userbot — `sessions/telethon-user.session`. В режиме `DEVELOP_MODE=bot` запускается только polling бота. Локальный и standalone Compose используют PostgreSQL 18, production Compose подключается к внешнему PostgreSQL.

Запускай `uv run --locked pytest tests/unit` и `make lint` для локальной проверки. Интеграционные тесты Telegram требуют отдельного окружения, описанного в [README.md](README.md).
