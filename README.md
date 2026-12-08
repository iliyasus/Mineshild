# MineShield

Веб-приложение на Flask для базы знаний игрового сервера: история мира,
сезоны и карточки участников.

**Демо на Vercel:** [https://mineshild.vercel.app](https://mineshild.vercel.app)

## Ключевые функции MVP

1. История сервера с редактированием администратором.
2. Архив сезонов и страницы с историей и участниками.
3. Поиск игроков и подробные карточки.
4. Избранное без аккаунта и персональная лента постов от избранных игроков.
5. Вход для игроков и администратора, редактирование собственного профиля.
6. Админ-панель для управления аккаунтами и контентом; объявления игроков
   отображаются на главной странице.

## Стек

- Python 3.12
- Flask и Jinja
- PostgreSQL on Neon in production; SQLite for local development and tests
- HTML, CSS и JavaScript
- Vercel Functions для демо-развёртывания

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
   `MINESHIELD_ADMIN_PASSWORD` (случайный пароль длиной 8-128 символов).
   Не добавляйте значения секретов в GitHub или этот README.
3. Запустите деплой и вставьте полученный адрес `*.vercel.app` в строку
   «Демо на Vercel» вверху этого файла.

В Vercel создайте таблицы автоматически при первом обращении приложения.
Neon connection string хранится в Vercel Environment Variables; не коммитьте
`.env.local`.
