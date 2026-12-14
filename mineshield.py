# Flask-приложение: настройки, база данных, авторизация и маршруты сайта.

from __future__ import annotations

import hashlib
import hmac
import io
import os
import re
import secrets
import sqlite3
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from functools import wraps
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import psycopg
from botocore.exceptions import BotoCoreError, ClientError
from dotenv import load_dotenv
from psycopg.rows import dict_row
from flask import (
    Flask,
    abort,
    flash,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash

import player_images

BASE_DIR = Path(__file__).resolve().parent
# Локальный файл окружения загружается только при прямом запуске приложения.
if __name__ == "__main__":
    load_dotenv(BASE_DIR / ".env.local")

# PostgreSQL выбирается по DATABASE_URL; без него используется SQLite.
# На Vercel файл SQLite находится во временном хранилище.
ON_VERCEL = bool(os.environ.get("VERCEL"))
DATABASE_URL = os.environ.get("DATABASE_URL")
if os.environ.get("MINESHIELD_DB"):
    DB_PATH = Path(os.environ["MINESHIELD_DB"])
elif ON_VERCEL:
    DB_PATH = Path("/tmp/mineshield-server-info.db")
else:
    DB_PATH = BASE_DIR / "server_info.db"

SECRET_KEY = os.environ.get("MINESHIELD_SECRET_KEY")
INITIAL_ADMIN_PASSWORD = os.environ.get("MINESHIELD_ADMIN_PASSWORD")
if INITIAL_ADMIN_PASSWORD and not 8 <= len(INITIAL_ADMIN_PASSWORD) <= 128:
    raise RuntimeError("MINESHIELD_ADMIN_PASSWORD must contain 8-128 characters.")
if ON_VERCEL:
    if os.environ.get("VERCEL_ENV") == "production" and not DATABASE_URL:
        raise RuntimeError("Set DATABASE_URL in the Vercel project settings.")
    if not SECRET_KEY:
        raise RuntimeError("Set MINESHIELD_SECRET_KEY in the Vercel project settings.")
    if not INITIAL_ADMIN_PASSWORD:
        raise RuntimeError("Set MINESHIELD_ADMIN_PASSWORD in the Vercel project settings.")
else:
    SECRET_KEY = SECRET_KEY or os.urandom(32)

app = Flask(
    __name__,
    static_folder=str(BASE_DIR / "public" / "static"),
    static_url_path="/static",
)
app.config.update(
    SECRET_KEY=SECRET_KEY,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=ON_VERCEL,
    MAX_CONTENT_LENGTH=3 * 1024 * 1024,
)
_initialized_databases: set[str] = set()
VISITOR_COOKIE_NAME = "mineshield_visitor"
VISITOR_COOKIE_MAX_AGE = 60 * 60 * 24 * 365


class PostgresConnection:
    """Адаптер запросов с плейсхолдерами SQLite для соединения PostgreSQL."""

    is_postgres = True

    def __init__(self, connection: psycopg.Connection):
        self._connection = connection

    def execute(self, query: str, parameters: tuple[Any, ...] = ()):
        return self._connection.execute(query.replace("?", "%s"), parameters)

    def commit(self) -> None:
        self._connection.commit()

    def close(self) -> None:
        self._connection.close()


DatabaseRow = sqlite3.Row | dict[str, Any]


# Общие данные для шаблонов, сессия пользователя и проверка доступа.
@app.context_processor
def inject_template_state() -> dict[str, Any]:
    static_dir = Path(app.static_folder or BASE_DIR / "static")
    return {
        "logo_available": ON_VERCEL
        or (static_dir / "images" / "logo.svg").is_file(),
        "current_user": get_current_user(),
        "csrf_token": get_csrf_token,
        "player_image_marker": player_images.MARKER,
    }


def get_csrf_token() -> str:
    if "csrf_token" not in session:
        session["csrf_token"] = secrets.token_urlsafe(32)
    return session["csrf_token"]


def get_visitor_key() -> str:
    return hashlib.sha256(g.visitor_id.encode("ascii")).hexdigest()


def valid_external_url(value: str) -> bool:
    try:
        parsed = urlsplit(value)
        return (
            parsed.scheme in {"http", "https"}
            and bool(parsed.hostname)
            and parsed.username is None
            and parsed.password is None
            and (parsed.port is None or 1 <= parsed.port <= 65535)
        )
    except ValueError:
        return False


def get_current_user() -> dict[str, str] | None:
    username = session.get("username")
    if not username:
        return None
    connection = connect_db()
    try:
        account = connection.execute(
            "SELECT username, role FROM accounts WHERE username = ?",
            (username,),
        ).fetchone()
    finally:
        connection.close()
    if account is None:
        session.clear()
        return None
    return dict(account)


def login_required(view: Callable) -> Callable:
    @wraps(view)
    def wrapped(*args, **kwargs):
        if get_current_user() is None:
            flash("Сначала войдите в аккаунт.", "error")
            return redirect(url_for("login"))
        return view(*args, **kwargs)

    return wrapped


def role_required(role: str) -> Callable:
    def decorate(view: Callable) -> Callable:
        @wraps(view)
        @login_required
        def wrapped(*args, **kwargs):
            user = get_current_user()
            if user is None or user["role"] != role:
                abort(403)
            return view(*args, **kwargs)

        return wrapped

    return decorate


def authenticate(username: str, password: str) -> bool:
    if len(password) > 256:
        return False
    connection = connect_db()
    try:
        account = connection.execute(
            "SELECT password FROM accounts WHERE username = ?",
            (username,),
        ).fetchone()
        if account is None or not isinstance(account["password"], str):
            return False
        stored_password = account["password"]
        if stored_password.startswith(("scrypt:", "pbkdf2:")):
            return check_password_hash(stored_password, password)
        if not hmac.compare_digest(stored_password, password):
            return False
        # При успешном входе старый пароль в открытом виде заменяется хешем.
        connection.execute(
            "UPDATE accounts SET password = ? WHERE username = ?",
            (generate_password_hash(password), username),
        )
        connection.commit()
        return True
    finally:
        connection.close()


def get_linked_player(username: str) -> DatabaseRow | None:
    connection = connect_db()
    try:
        return connection.execute(
            """
            SELECT id, name, season_id, info, status, image_file_id
            FROM players
            WHERE linked_account = ?
            """,
            (username,),
        ).fetchone()
    finally:
        connection.close()


def valid_account_name(username: str) -> bool:
    return 3 <= len(username) <= 32 and all(
        character.isalnum() or character in "_.-" for character in username
    )


def connect_db(db_path: Path | str | None = None) -> sqlite3.Connection | PostgresConnection:
    if db_path is None and DATABASE_URL:
        return PostgresConnection(psycopg.connect(DATABASE_URL, row_factory=dict_row))
    connection = sqlite3.connect(db_path or DB_PATH)
    connection.row_factory = sqlite3.Row
    return connection


def init_db(db_path: Path | str | None = None) -> None:
    """Создать таблицы, обновить старую схему и добавить начальные данные."""
    if db_path is None and DATABASE_URL:
        sqlite_id_column = "BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY"
        timestamp_column = "TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP"
        connection = connect_db()
    else:
        path = Path(db_path or DB_PATH)
        path.parent.mkdir(parents=True, exist_ok=True)
        sqlite_id_column = "INTEGER PRIMARY KEY AUTOINCREMENT"
        timestamp_column = "TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP"
        connection = connect_db(path)
    try:
        schema_statements = [
            """
            CREATE TABLE IF NOT EXISTS accounts (
                username TEXT PRIMARY KEY,
                password TEXT,
                role TEXT
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS server_history (
                id INTEGER PRIMARY KEY,
                text TEXT
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS seasons (
                id INTEGER PRIMARY KEY,
                history_text TEXT
            )
            """,
            f"""
            CREATE TABLE IF NOT EXISTS players (
                id {sqlite_id_column},
                name TEXT,
                season_id INTEGER,
                info TEXT,
                status TEXT,
                linked_account TEXT,
                image_file_id TEXT
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS favorites (
                chat_id INTEGER,
                player_id INTEGER,
                PRIMARY KEY (chat_id, player_id)
            )
            """,
            f"""
            CREATE TABLE IF NOT EXISTS announcements (
                id {sqlite_id_column},
                player_id INTEGER NOT NULL,
                text TEXT NOT NULL,
                created_at {timestamp_column}
            )
            """,
            f"""
            CREATE TABLE IF NOT EXISTS visitor_favorites (
                visitor_id TEXT NOT NULL,
                player_id INTEGER NOT NULL,
                created_at {timestamp_column},
                after_post_id BIGINT NOT NULL DEFAULT 0,
                PRIMARY KEY (visitor_id, player_id)
            )
            """,
        ]
        for statement in schema_statements:
            connection.execute(statement)

        if getattr(connection, "is_postgres", False):
            connection.execute(
                "ALTER TABLE announcements ADD COLUMN IF NOT EXISTS url TEXT"
            )
            connection.execute(
                """
                ALTER TABLE visitor_favorites
                ADD COLUMN IF NOT EXISTS after_post_id BIGINT NOT NULL DEFAULT 0
                """
            )
        else:
            announcement_columns = connection.execute(
                "PRAGMA table_info(announcements)"
            ).fetchall()
            if not any(column["name"] == "url" for column in announcement_columns):
                connection.execute("ALTER TABLE announcements ADD COLUMN url TEXT")
            favorite_columns = connection.execute(
                "PRAGMA table_info(visitor_favorites)"
            ).fetchall()
            if not any(column["name"] == "after_post_id" for column in favorite_columns):
                connection.execute(
                    """
                    ALTER TABLE visitor_favorites
                    ADD COLUMN after_post_id BIGINT NOT NULL DEFAULT 0
                    """
                )

        if INITIAL_ADMIN_PASSWORD:
            connection.execute(
                """
                INSERT INTO accounts (username, password, role)
                VALUES ('admin', ?, 'admin')
                ON CONFLICT DO NOTHING
                """,
                (generate_password_hash(INITIAL_ADMIN_PASSWORD),),
            )
        connection.execute(
            """
            INSERT INTO server_history (id, text)
            VALUES (1, ?)
            ON CONFLICT DO NOTHING
            """,
            (
                "MineShield — история игроков, событий и сезонов сервера. "
                "Здесь можно познакомиться с проектом и его участниками.",
            ),
        )
        for season_id in range(1, 5):
            connection.execute(
                """
                INSERT INTO seasons (id, history_text)
                VALUES (?, ?)
                ON CONFLICT DO NOTHING
                """,
                (
                    season_id,
                    f"В этом разделе собраны события {season_id} сезона.",
                ),
            )

        connection.commit()
    finally:
        connection.close()


def get_server_history() -> str:
    connection = connect_db()
    try:
        row = connection.execute(
            "SELECT text FROM server_history WHERE id = 1"
        ).fetchone()
        return row["text"] if row and row["text"] else "Информация пока не добавлена."
    finally:
        connection.close()


def get_seasons() -> list[DatabaseRow]:
    connection = connect_db()
    try:
        return connection.execute(
            "SELECT id, history_text FROM seasons ORDER BY id"
        ).fetchall()
    finally:
        connection.close()


def get_player_count() -> int:
    connection = connect_db()
    try:
        return connection.execute(
            "SELECT COUNT(*) AS player_count FROM players"
        ).fetchone()["player_count"]
    finally:
        connection.close()


def get_admin_players() -> list[DatabaseRow]:
    connection = connect_db()
    try:
        return connection.execute(
            """
            SELECT id, name, season_id, info, status, linked_account
            FROM players
            ORDER BY lower(name)
            """
        ).fetchall()
    finally:
        connection.close()


def get_player_accounts() -> list[DatabaseRow]:
    connection = connect_db()
    try:
        return connection.execute(
            "SELECT username FROM accounts WHERE role = 'player' ORDER BY username"
        ).fetchall()
    finally:
        connection.close()


def post_expiration_cutoff() -> str:
    return (datetime.now(timezone.utc) - timedelta(days=7)).strftime(
        "%Y-%m-%d %H:%M:%S.%f"
    )


def get_visitor_posts(visitor_id: str, limit: int = 100) -> list[DatabaseRow]:
    connection = connect_db()
    try:
        return connection.execute(
            """
            SELECT
                announcements.id,
                announcements.text,
                announcements.url,
                announcements.created_at,
                players.id AS player_id,
                players.name
            FROM announcements
            JOIN players ON players.id = announcements.player_id
            JOIN visitor_favorites
                ON visitor_favorites.player_id = players.id
                AND visitor_favorites.visitor_id = ?
                AND announcements.id > visitor_favorites.after_post_id
            WHERE announcements.created_at > ?
            ORDER BY announcements.id DESC
            LIMIT ?
            """,
            (visitor_id, post_expiration_cutoff(), limit),
        ).fetchall()
    finally:
        connection.close()


def sync_visitor_favorites(visitor_id: str, requested_ids: set[int]) -> tuple[list[int], bool]:
    connection = connect_db()
    try:
        available_ids = {
            row["id"] for row in connection.execute("SELECT id FROM players").fetchall()
        }
        desired_ids = requested_ids & available_ids
        current_ids = {
            row["player_id"]
            for row in connection.execute(
                "SELECT player_id FROM visitor_favorites WHERE visitor_id = ?",
                (visitor_id,),
            ).fetchall()
        }
        for player_id in current_ids - desired_ids:
            connection.execute(
                """
                DELETE FROM visitor_favorites
                WHERE visitor_id = ? AND player_id = ?
                """,
                (visitor_id, player_id),
            )
        for player_id in desired_ids - current_ids:
            # Подписка показывает только посты, созданные после добавления игрока.
            latest_post = connection.execute(
                """
                SELECT COALESCE(MAX(id), 0) AS latest_post_id
                FROM announcements
                WHERE player_id = ?
                """,
                (player_id,),
            ).fetchone()
            connection.execute(
                """
                INSERT INTO visitor_favorites (
                    visitor_id, player_id, after_post_id
                )
                VALUES (?, ?, ?)
                ON CONFLICT DO NOTHING
                """,
                (visitor_id, player_id, latest_post["latest_post_id"]),
            )
        connection.commit()
        return sorted(desired_ids), current_ids != desired_ids
    finally:
        connection.close()


def get_players(query: str = "", season_id: int | None = None) -> list[dict[str, Any]]:
    connection = connect_db()
    try:
        if season_id is None:
            rows = connection.execute(
                "SELECT id, name, season_id, status, image_file_id FROM players ORDER BY lower(name)"
            ).fetchall()
        else:
            rows = connection.execute(
                """
                SELECT id, name, season_id, status, image_file_id
                FROM players
                WHERE season_id = ?
                ORDER BY lower(name)
                """,
                (season_id,),
            ).fetchall()
    finally:
        connection.close()

    normalized_query = query.casefold()
    players = [dict(row) for row in rows]
    if normalized_query:
        players = [
            player
            for player in players
            if normalized_query in (player["name"] or "").casefold()
        ]
    return players


# Публичная главная страница и маршруты входа и управления аккаунтом.
@app.get("/")
def home():
    return render_template(
        "index.html",
        player_count=get_player_count(),
        seasons=get_seasons(),
    )


@app.route("/login", methods=["GET", "POST"])
def login():
    if get_current_user() is not None:
        return redirect(url_for("home"))
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        if authenticate(username, password):
            session.clear()
            session["username"] = username
            flash("Вы вошли в аккаунт.", "success")
            return redirect(url_for("home"))
        flash("Неверный логин или пароль.", "error")
    return render_template("login.html")


@app.post("/logout")
@login_required
def logout():
    session.clear()
    flash("Вы вышли из аккаунта.", "success")
    return redirect(url_for("home"))


@app.route("/account/password", methods=["GET", "POST"])
@login_required
def change_password():
    username = get_current_user()["username"]
    if request.method == "POST":
        current_password = request.form.get("current_password", "")
        new_password = request.form.get("new_password", "")
        confirmation = request.form.get("confirmation", "")
        if not authenticate(username, current_password):
            flash("Текущий пароль указан неверно.", "error")
        elif len(new_password) < 8 or len(new_password) > 128:
            flash("Новый пароль должен содержать от 8 до 128 символов.", "error")
        elif new_password != confirmation:
            flash("Новые пароли не совпадают.", "error")
        else:
            connection = connect_db()
            try:
                connection.execute(
                    "UPDATE accounts SET password = ? WHERE username = ?",
                    (generate_password_hash(new_password), username),
                )
                connection.commit()
            finally:
                connection.close()
            flash("Пароль изменён.", "success")
            return redirect(url_for("change_password"))
    return render_template("change_password.html")


# Профиль игрока, его изображение и публикации.
@app.route("/profile", methods=["GET", "POST"])
@role_required("player")
def profile():
    user = get_current_user()
    player = get_linked_player(user["username"])
    seasons = get_seasons()
    if request.method == "POST":
        if player is None:
            name = request.form.get("name", "").strip()
            status = request.form.get("status", "").strip()
            info = request.form.get("info", "").strip()
            try:
                season_id = int(request.form.get("season_id", ""))
            except ValueError:
                season_id = 0

            if not name or len(name) > 80 or len(status) > 80 or len(info) > 2000:
                flash("Проверьте имя, статус и описание карточки.", "error")
            elif not any(season["id"] == season_id for season in seasons):
                flash("Выберите существующий сезон.", "error")
            else:
                connection = connect_db()
                try:
                    if not getattr(connection, "is_postgres", False):
                        connection.execute("BEGIN IMMEDIATE")
                    existing_player = connection.execute(
                        "SELECT 1 FROM players WHERE linked_account = ?",
                        (user["username"],),
                    ).fetchone()
                    if existing_player:
                        flash("У аккаунта уже есть карточка игрока.", "error")
                    else:
                        connection.execute(
                            """
                            INSERT INTO players (
                                name, season_id, info, status, linked_account
                            )
                            VALUES (?, ?, ?, ?, ?)
                            """,
                            (name, season_id, info, status, user["username"]),
                        )
                        connection.commit()
                        flash("Карточка игрока создана.", "success")
                        return redirect(url_for("profile"))
                finally:
                    connection.close()
        else:
            name = request.form.get("name", "").strip()
            status = request.form.get("status", "").strip()
            info = request.form.get("info", "").strip()
            if not name or len(name) > 80 or len(status) > 80 or len(info) > 2000:
                flash("Проверьте имя, статус и описание карточки.", "error")
            else:
                connection = connect_db()
                try:
                    connection.execute(
                        """
                        UPDATE players
                        SET name = ?, status = ?, info = ?
                        WHERE id = ?
                        """,
                        (name, status, info, player["id"]),
                    )
                    connection.commit()
                finally:
                    connection.close()
                flash("Карточка игрока сохранена.", "success")
                return redirect(url_for("profile"))
    return render_template("profile.html", player=player, seasons=seasons)


@app.post("/profile/image")
@role_required("player")
def update_profile_image():
    upload = request.files.get("image")
    if upload is None:
        flash("Выберите изображение.", "error")
        return redirect(url_for("profile"))
    try:
        image = player_images.prepare_image(upload.stream)
    except ValueError as exc:
        flash(str(exc), "error")
        return redirect(url_for("profile"))

    username = get_current_user()["username"]
    connection = connect_db()
    try:
        postgres = getattr(connection, "is_postgres", False)
        if not postgres:
            connection.execute("BEGIN IMMEDIATE")
        player = connection.execute(
            "SELECT id FROM players WHERE linked_account = ?"
            + (" FOR UPDATE" if postgres else ""),
            (username,),
        ).fetchone()
        if player is None:
            abort(404)
        player_images.storage_client().put_object(
            Bucket=player_images.BUCKET,
            Key=player_images.object_key(player["id"]),
            Body=image,
            ContentType="image/webp",
            CacheControl="no-store",
        )
        connection.execute(
            "UPDATE players SET image_file_id = ? WHERE id = ?",
            (player_images.MARKER, player["id"]),
        )
        connection.commit()
    except (RuntimeError, BotoCoreError, ClientError):
        app.logger.exception("Player image upload failed")
        flash("Не удалось подтвердить сохранение изображения. Проверьте карточку и попробуйте снова.", "error")
        return redirect(url_for("profile"))
    finally:
        connection.close()
    flash("Изображение карточки обновлено.", "success")
    return redirect(url_for("profile"))


@app.post("/profile/announcement")
@role_required("player")
def create_announcement():
    user = get_current_user()
    player = get_linked_player(user["username"])
    text = request.form.get("text", "").strip()
    url = request.form.get("url", "").strip()
    if player is None:
        flash("К аккаунту пока не привязана карточка игрока.", "error")
    elif (
        (not text and not url)
        or len(text) > 500
        or len(url) > 2048
        or (url and not valid_external_url(url))
    ):
        flash("Добавьте текст или корректную ссылку на сайт (до 2048 символов).", "error")
    else:
        connection = connect_db()
        try:
            connection.execute(
                "INSERT INTO announcements (player_id, text, url) VALUES (?, ?, ?)",
                (player["id"], text, url or None),
            )
            connection.commit()
        finally:
            connection.close()
        flash("Пост опубликован и появится в сообщениях подписчиков.", "success")
    return redirect(url_for("profile"))


@app.get("/admin")
@role_required("admin")
def admin():
    return render_template(
        "admin.html",
        history_text=get_server_history(),
        seasons=get_seasons(),
        players=get_admin_players(),
        accounts=get_player_accounts(),
    )


@app.before_request
def ensure_database_initialized() -> None:
    # Идентификатор посетителя нужен для избранного без аккаунта.
    visitor_cookie = request.cookies.get(VISITOR_COOKIE_NAME, "")
    valid_visitor_cookie = bool(re.fullmatch(r"[A-Za-z0-9_-]{43}", visitor_cookie))
    g.visitor_id = visitor_cookie if valid_visitor_cookie else secrets.token_urlsafe(32)
    g.new_visitor_cookie = not valid_visitor_cookie

    if DATABASE_URL:
        database_key = "postgres"
        database_path = None
    else:
        database_path = Path(DB_PATH).resolve()
        database_key = str(database_path)
    if database_key not in _initialized_databases:
        init_db(database_path)
        _initialized_databases.add(database_key)
    # Все POST-запросы, включая JSON API, проверяются на CSRF.
    if request.method == "POST":
        expected = session.get("csrf_token", "")
        submitted = request.form.get("csrf_token", "") or request.headers.get(
            "X-CSRF-Token", ""
        )
        if (
            not expected
            or not submitted
            or not submitted.isascii()
            or not hmac.compare_digest(expected, submitted)
        ):
            abort(400)


@app.after_request
def persist_visitor_cookie(response):
    if getattr(g, "new_visitor_cookie", False):
        response.set_cookie(
            VISITOR_COOKIE_NAME,
            g.visitor_id,
            max_age=VISITOR_COOKIE_MAX_AGE,
            httponly=True,
            secure=ON_VERCEL,
            samesite="Lax",
            path="/",
        )
    return response


@app.post("/api/favorites/sync")
def sync_favorites():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify(error="Expected a JSON object."), 400
    requested = payload.get("favorite_ids")
    if not isinstance(requested, list) or len(requested) > 500:
        return jsonify(error="favorite_ids must be a list of at most 500 IDs."), 400

    requested_ids: set[int] = set()
    for value in requested:
        if isinstance(value, bool) or not str(value).isascii() or not str(value).isdigit():
            return jsonify(error="Favorite IDs must be positive integers."), 400
        player_id = int(value)
        if player_id <= 0:
            return jsonify(error="Favorite IDs must be positive integers."), 400
        requested_ids.add(player_id)

    favorite_ids, changed = sync_visitor_favorites(
        get_visitor_key(), requested_ids
    )
    return jsonify(favorite_ids=favorite_ids, changed=changed)


# Изменение контента и управление аккаунтами доступны только администратору.
@app.post("/admin/history")
@role_required("admin")
def update_history():
    text = request.form.get("text", "").strip()
    if not text or len(text) > 10000:
        flash("История должна содержать от 1 до 10000 символов.", "error")
    else:
        connection = connect_db()
        try:
            connection.execute(
                "UPDATE server_history SET text = ? WHERE id = 1", (text,)
            )
            connection.commit()
        finally:
            connection.close()
        flash("История сервера обновлена.", "success")
    return redirect(url_for("admin"))


@app.post("/admin/seasons/<int:season_id>")
@role_required("admin")
def update_season(season_id: int):
    text = request.form.get("history_text", "").strip()
    if not text or len(text) > 5000:
        flash("История сезона должна содержать от 1 до 5000 символов.", "error")
    else:
        connection = connect_db()
        try:
            cursor = connection.execute(
                "UPDATE seasons SET history_text = ? WHERE id = ?",
                (text, season_id),
            )
            connection.commit()
        finally:
            connection.close()
        if cursor.rowcount:
            flash(f"История сезона {season_id} обновлена.", "success")
        else:
            abort(404)
    return redirect(url_for("admin"))


@app.post("/admin/accounts")
@role_required("admin")
def create_player_account():
    username = request.form.get("username", "").strip()
    password = request.form.get("password", "")
    if not valid_account_name(username):
        flash("Логин: от 3 до 32 букв, цифр или символов . _ -.", "error")
    elif len(password) < 8 or len(password) > 128:
        flash("Пароль должен содержать от 8 до 128 символов.", "error")
    else:
        connection = connect_db()
        try:
            cursor = connection.execute(
                """
                INSERT INTO accounts (username, password, role)
                VALUES (?, ?, 'player')
                ON CONFLICT DO NOTHING
                """,
                (username, generate_password_hash(password)),
            )
            connection.commit()
        finally:
            connection.close()
        if cursor.rowcount:
            flash(f"Аккаунт игрока «{username}» создан.", "success")
        else:
            flash("Аккаунт с таким логином уже существует.", "error")
    return redirect(url_for("admin"))


@app.post("/admin/accounts/<username>/password")
@role_required("admin")
def reset_player_account_password(username: str):
    new_password = request.form.get("new_password", "")
    confirmation = request.form.get("confirmation", "")
    if len(new_password) < 8 or len(new_password) > 128:
        flash("Пароль должен содержать от 8 до 128 символов.", "error")
    elif new_password != confirmation:
        flash("Пароли не совпадают.", "error")
    else:
        connection = connect_db()
        try:
            cursor = connection.execute(
                """
                UPDATE accounts SET password = ?
                WHERE username = ? AND role = 'player'
                """,
                (generate_password_hash(new_password), username),
            )
            connection.commit()
        finally:
            connection.close()
        if not cursor.rowcount:
            abort(404)
        flash(f"Пароль аккаунта «{username}» изменён.", "success")
    return redirect(url_for("admin"))


@app.post("/admin/accounts/<username>/delete")
@role_required("admin")
def delete_player_account(username: str):
    connection = connect_db()
    try:
        cursor = connection.execute(
            "DELETE FROM accounts WHERE username = ? AND role = 'player'",
            (username,),
        )
        if cursor.rowcount:
            connection.execute(
                "UPDATE players SET linked_account = NULL WHERE linked_account = ?",
                (username,),
            )
            connection.commit()
    finally:
        connection.close()
    if not cursor.rowcount:
        abort(404)
    flash(f"Аккаунт «{username}» удалён; карточка игрока сохранена.", "success")
    return redirect(url_for("admin"))


@app.post("/admin/players")
@role_required("admin")
def create_player_card():
    name = request.form.get("name", "").strip()
    status = request.form.get("status", "").strip()
    info = request.form.get("info", "").strip()
    linked_account = request.form.get("linked_account", "").strip() or None
    try:
        season_id = int(request.form.get("season_id", ""))
    except ValueError:
        season_id = 0

    connection = connect_db()
    try:
        season_exists = connection.execute(
            "SELECT 1 FROM seasons WHERE id = ?", (season_id,)
        ).fetchone()
        account_valid = True
        if linked_account:
            account_valid = connection.execute(
                """
                SELECT 1 FROM accounts
                WHERE username = ? AND role = 'player'
                """,
                (linked_account,),
            ).fetchone() is not None and connection.execute(
                "SELECT 1 FROM players WHERE linked_account = ?",
                (linked_account,),
            ).fetchone() is None

        if not name or len(name) > 80 or len(status) > 80 or len(info) > 2000:
            flash("Проверьте имя, статус и описание карточки.", "error")
        elif season_exists is None:
            flash("Выберите существующий сезон.", "error")
        elif not account_valid:
            flash("Аккаунт не найден, не является игроком или уже привязан.", "error")
        else:
            connection.execute(
                """
                INSERT INTO players (name, season_id, info, status, linked_account)
                VALUES (?, ?, ?, ?, ?)
                """,
                (name, season_id, info, status, linked_account),
            )
            connection.commit()
            flash(f"Карточка игрока «{name}» создана.", "success")
    finally:
        connection.close()
    return redirect(url_for("admin"))


@app.post("/admin/players/<int:player_id>/update")
@role_required("admin")
def update_player_card(player_id: int):
    name = request.form.get("name", "").strip()
    status = request.form.get("status", "").strip()
    info = request.form.get("info", "").strip()
    try:
        season_id = int(request.form.get("season_id", ""))
    except ValueError:
        season_id = 0

    connection = connect_db()
    try:
        season_exists = connection.execute(
            "SELECT 1 FROM seasons WHERE id = ?", (season_id,)
        ).fetchone()
        if not name or len(name) > 80 or len(status) > 80 or len(info) > 2000:
            flash("Проверьте имя, статус и описание карточки.", "error")
        elif season_exists is None:
            flash("Выберите существующий сезон.", "error")
        else:
            cursor = connection.execute(
                """
                UPDATE players
                SET name = ?, season_id = ?, status = ?, info = ?
                WHERE id = ?
                """,
                (name, season_id, status, info, player_id),
            )
            connection.commit()
            if cursor.rowcount:
                flash(f"Карточка игрока «{name}» обновлена.", "success")
            else:
                abort(404)
    finally:
        connection.close()
    return redirect(url_for("admin"))


@app.post("/admin/players/<int:player_id>/delete")
@role_required("admin")
def delete_player_card(player_id: int):
    connection = connect_db()
    try:
        postgres = getattr(connection, "is_postgres", False)
        if not postgres:
            connection.execute("BEGIN IMMEDIATE")
        player = connection.execute(
            "SELECT image_file_id FROM players WHERE id = ?"
            + (" FOR UPDATE" if postgres else ""),
            (player_id,),
        ).fetchone()
        if player is None:
            abort(404)
        if player["image_file_id"] == player_images.MARKER:
            player_images.storage_client().delete_object(
                Bucket=player_images.BUCKET,
                Key=player_images.object_key(player_id),
            )
        connection.execute(
            "DELETE FROM visitor_favorites WHERE player_id = ?", (player_id,)
        )
        connection.execute("DELETE FROM favorites WHERE player_id = ?", (player_id,))
        connection.execute("DELETE FROM announcements WHERE player_id = ?", (player_id,))
        cursor = connection.execute("DELETE FROM players WHERE id = ?", (player_id,))
        connection.commit()
    except (RuntimeError, BotoCoreError, ClientError):
        app.logger.exception("Player image deletion failed")
        flash("Не удалось подтвердить удаление изображения. Карточка не удалена; проверьте её.", "error")
        return redirect(url_for("admin"))
    finally:
        connection.close()
    if not cursor.rowcount:
        abort(404)
    flash("Карточка игрока удалена.", "success")
    return redirect(url_for("admin"))


# Публичные страницы истории, сезонов, игроков, избранного и сообщений.
@app.get("/history")
def history():
    return render_template("history.html", history_text=get_server_history())


@app.get("/seasons")
def seasons():
    return render_template("seasons.html", seasons=get_seasons())


@app.get("/seasons/<int:season_id>")
def season_detail(season_id: int):
    connection = connect_db()
    try:
        season = connection.execute(
            "SELECT id, history_text FROM seasons WHERE id = ?",
            (season_id,),
        ).fetchone()
    finally:
        connection.close()
    if season is None:
        abort(404)
    return render_template(
        "season_detail.html",
        season=season,
        players=get_players(season_id=season_id),
    )


@app.get("/players")
def players():
    query = request.args.get("q", "").strip()
    return render_template(
        "players.html",
        query=query,
        players=get_players(query),
        searched=bool(query),
    )


@app.get("/favorites")
def favorites():
    return render_template("favorites.html", players=get_players())


@app.get("/messages")
def messages():
    return render_template(
        "messages.html",
        messages=get_visitor_posts(get_visitor_key()),
    )


# Cron удаляет устаревшие посты только при наличии правильного секрета.
@app.get("/internal/cleanup-posts")
def cleanup_posts():
    secret = os.environ.get("CRON_SECRET")
    authorization = request.headers.get("Authorization", "")
    if not secret or not hmac.compare_digest(
        authorization.encode("utf-8"), f"Bearer {secret}".encode("utf-8")
    ):
        abort(401)
    connection = connect_db()
    try:
        cursor = connection.execute(
            "DELETE FROM announcements WHERE created_at <= ?",
            (post_expiration_cutoff(),),
        )
        deleted = cursor.rowcount
        connection.commit()
    finally:
        connection.close()
    return jsonify(deleted=deleted)


@app.get("/players/<int:player_id>")
def player_detail(player_id: int):
    connection = connect_db()
    try:
        player = connection.execute(
            """
            SELECT id, name, season_id, info, status, image_file_id
            FROM players
            WHERE id = ?
            """,
            (player_id,),
        ).fetchone()
    finally:
        connection.close()
    if player is None:
        abort(404)
    return render_template("player_detail.html", player=player)


@app.get("/players/<int:player_id>/image")
def player_image(player_id: int):
    connection = connect_db()
    try:
        player = connection.execute(
            "SELECT image_file_id FROM players WHERE id = ?", (player_id,)
        ).fetchone()
    finally:
        connection.close()
    if player is None or player["image_file_id"] != player_images.MARKER:
        abort(404)
    try:
        image = player_images.storage_client().get_object(
            Bucket=player_images.BUCKET, Key=player_images.object_key(player_id)
        )["Body"].read()
    except (RuntimeError, BotoCoreError, ClientError):
        app.logger.exception("Player image download failed")
        abort(502)
    response = send_file(io.BytesIO(image), mimetype="image/webp")
    response.headers["Cache-Control"] = "no-store"
    return response


@app.errorhandler(404)
def not_found(_error):
    return render_template("404.html"), 404


@app.errorhandler(403)
def forbidden(_error):
    return render_template("403.html"), 403


# Прямой запуск предназначен для локальной разработки; app.py используется Vercel.
if __name__ == "__main__":
    app.run(
        host="127.0.0.1",
        port=int(os.environ.get("PORT", "5000")),
        debug=os.environ.get("FLASK_DEBUG") == "1",
    )
