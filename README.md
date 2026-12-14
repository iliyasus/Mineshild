<!-- Описание проекта, его файлов, запуска и развёртывания. -->
# MineShield

Веб-приложение на Flask для базы знаний игрового сервера: история мира,
сезоны и карточки участников.

**Демо на Vercel:** [https://mineshild.vercel.app](https://mineshild.vercel.app)

## Ключевые функции MVP

1. История сервера с редактированием администратором.
2. Архив сезонов и страницы с историей и участниками.
3. Поиск игроков и подробные карточки.
4. Избранное без аккаунта и лента постов от избранных игроков: посты видны
   неделю, после чего удаляются при ежедневной очистке.
5. Вход для игроков и администратора, редактирование собственного профиля и
   загрузка одной картинки игрока.
6. Админ-панель для управления аккаунтами и контентом; объявления игроков
   отображаются на главной странице.

## Стек

- Python 3.12
- Flask и Jinja
- PostgreSQL on Neon in production; SQLite for local development and tests
- HTML, CSS и JavaScript
- Vercel Functions для демо-развёртывания

## Структура проекта

- `mineshield.py` — настройки и запуск Flask-приложения, работа с базой,
  авторизация и маршруты сайта.
- `app.py` — точка входа приложения на Vercel.
- `player_images.py` — проверка и обработка изображений игроков и работа
  с объектным хранилищем.
- `templates/` — Jinja-шаблоны страниц, форм и сообщений об ошибках.
- `public/static/favorites.js` — избранное в браузере и его синхронизация
  с сервером; `public/static/style.css` — оформление страниц.
- `tests/test_mineshield.py` — проверки поведения приложения.
- `neon.ts` и `vercel.json` — конфигурация сервисов и развёртывания.
- `__init__.py` — обозначает каталог как пакет Python.
- `requirements.txt` — зависимости Python; `package.json` — зависимости
  JavaScript; `package-lock.json` — зафиксированные версии их зависимостей.
- `.python-version` — версия Python для инструментов, которые читают этот файл;
  `.gitignore` — исключения для Git.
- `AGENTS.md` — инструкции для AI-помощников; `MVP_PROGRESS.md` и
  `REFLECTION.md` — отчёт о работе и рефлексия.

Форматы JSON и `.python-version` не поддерживают комментарии, поэтому назначение
`vercel.json`, `package.json`, `package-lock.json` и `.python-version`
описано здесь, без изменения содержимого этих файлов.

## Локальный запуск (PowerShell)

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
py -m pip install -r requirements.txt
$env:MINESHIELD_ADMIN_PASSWORD = Read-Host "Пароль администратора (8-128 символов)"
$env:MINESHIELD_SECRET_KEY = py -c "import secrets; print(secrets.token_hex(32))"
py mineshield.py
```

Для локального запуска приложение использует SQLite. Если в корне проекта
есть `.env.local` с `DATABASE_URL`, при запуске `py mineshield.py` будет
использоваться Neon. Откройте <http://127.0.0.1:5000>. При первом создании
базы приложение создаёт аккаунт `admin` с паролем из
`MINESHIELD_ADMIN_PASSWORD`. Уже существующий аккаунт не меняет пароль при
смене переменной окружения.

## Проверки

```powershell
py -m pytest -q
```

## Развёртывание на Vercel

1. Импортируйте GitHub-репозиторий в Vercel. Проект настроен через `app.py`,
   `requirements.txt`, `vercel.json` и каталог `public/`.
2. В настройках проекта задайте `DATABASE_URL` (строка Neon, pooled),
   `MINESHIELD_SECRET_KEY` (сгенерируйте командой
   `py -c "import secrets; print(secrets.token_hex(32))"`) и
   `MINESHIELD_ADMIN_PASSWORD` (случайный пароль длиной 8-128 символов) и
   `CRON_SECRET` (случайный секрет для ежедневной очистки постов).
   Не добавляйте значения секретов в GitHub или этот README.
3. Создайте приватный bucket `player-images` в Neon Object Storage и задайте
   в Vercel переменные `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`,
   `AWS_ENDPOINT_URL_S3`, `AWS_REGION` для той же ветки Neon, что и база.
   Bucket объявлен в `neon.ts`; применяйте конфигурацию сначала к тестовой ветке.
4. Запустите деплой и вставьте полученный адрес `*.vercel.app` в строку
   «Демо на Vercel» вверху этого файла.

В Vercel создайте таблицы автоматически при первом обращении приложения.
Neon connection string хранится в Vercel Environment Variables; не коммитьте
`.env.local`.

Пост скрывается через 7 суток, затем удаляется ежедневным Vercel Cron; при
сбое или задержке Cron физическое удаление также задержится. Без `CRON_SECRET`
очистка не выполняется. При замене изображения в текущей ветке перезаписывается
один объект игрока. Neon может хранить данные в истории и других ветках;
удаление из текущей ветки не гарантирует немедленного удаления этих копий.
Картинки принимаются в форматах JPEG, PNG и WebP размером до 2 МБ,
уменьшаются до 512 пикселей и сохраняются в WebP размером не более 200 КБ.
