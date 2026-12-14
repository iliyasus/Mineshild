# Тесты маршрутов, базы данных, доступа и других функций MineShield.
import io
from datetime import datetime, timezone

import pytest
from PIL import Image

import mineshield
import player_images

TEST_ADMIN_PASSWORD = "test-admin-pass"


def post_as(client, path, data):
    with client.session_transaction() as browser_session:
        token = browser_session.get("csrf_token")
    if token is None:
        client.get("/")
        with client.session_transaction() as browser_session:
            token = browser_session.get("csrf_token")
    if token is None:
        client.get("/login")
        with client.session_transaction() as browser_session:
            token = browser_session["csrf_token"]
    return client.post(path, data={**data, "csrf_token": token})


def post_json_as(client, path, data):
    client.get("/")
    with client.session_transaction() as browser_session:
        token = browser_session["csrf_token"]
    return client.post(
        path,
        json=data,
        headers={"X-CSRF-Token": token},
    )


def login_as_admin(client):
    response = post_as(
        client,
        "/login",
        {"username": "admin", "password": TEST_ADMIN_PASSWORD},
    )
    assert response.status_code == 302


def seed_test_players(database):
    connection = mineshield.connect_db(database)
    try:
        connection.executemany(
            """
            INSERT INTO players (id, name, season_id, info, status)
            VALUES (?, ?, ?, ?, ?)
            """,
            [
                (1, "Луна", 4, "Исследует мир", "Активен"),
                (2, "Редстоун", 3, "Любит механизмы", "Участник"),
                (3, "Блок", 2, "Строит города", "На паузе"),
            ],
        )
        connection.commit()
    finally:
        connection.close()


def make_client(monkeypatch, tmp_path):
    database = tmp_path / "test_server_info.db"
    monkeypatch.setattr(mineshield, "DB_PATH", database)
    monkeypatch.setattr(mineshield, "INITIAL_ADMIN_PASSWORD", TEST_ADMIN_PASSWORD)
    mineshield.init_db(database)
    seed_test_players(database)
    mineshield.app.config.update(TESTING=True)
    return mineshield.app.test_client()


def test_new_database_does_not_seed_demo_players(monkeypatch, tmp_path):
    database = tmp_path / "empty_server_info.db"
    monkeypatch.setattr(mineshield, "DB_PATH", database)

    mineshield.init_db(database)

    assert mineshield.get_player_count() == 0
    assert mineshield.get_players("Луна") == []
    assert mineshield.get_players("Редстоун") == []
    assert mineshield.get_players("Блок") == []


def test_home_shows_site_navigation_and_fixture_players(monkeypatch, tmp_path):
    client = make_client(monkeypatch, tmp_path)

    response = client.get("/")

    assert response.status_code == 200
    assert b"MineShield" in response.data
    assert b'class="brand-name"' in response.data
    assert "Архив сезонов".encode() in response.data
    assert b'class="hero-art"' not in response.data


def test_custom_logo_is_shown_only_in_header(monkeypatch, tmp_path):
    client = make_client(monkeypatch, tmp_path)
    static_dir = tmp_path / "static"
    logo_path = static_dir / "images" / "logo.svg"
    logo_path.parent.mkdir(parents=True)
    logo_path.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg"></svg>',
        encoding="utf-8",
    )
    monkeypatch.setattr(mineshield.app, "static_folder", str(static_dir))

    response = client.get("/")

    assert response.status_code == 200
    assert response.data.count(b'<img class="brand-logo"') == 1
    assert b'class="brand-mark"' not in response.data
    assert b'class="brand-name"' in response.data


def test_project_logo_is_served_with_brand_name(monkeypatch, tmp_path):
    client = make_client(monkeypatch, tmp_path)

    home = client.get("/")
    logo = client.get("/static/images/logo.svg")

    assert home.status_code == 200
    assert b'<link rel="icon" type="image/svg+xml" href="/static/images/logo.svg">' in home.data
    assert b'class="brand-name"' in home.data
    assert logo.status_code == 200
    assert logo.mimetype == "image/svg+xml"


def test_vercel_public_logo_does_not_depend_on_function_filesystem(
    monkeypatch, tmp_path
):
    client = make_client(monkeypatch, tmp_path)
    monkeypatch.setattr(mineshield, "ON_VERCEL", True)
    monkeypatch.setattr(mineshield.app, "static_folder", str(tmp_path / "missing"))

    response = client.get("/")

    assert response.status_code == 200
    assert b"/static/images/logo.svg" in response.data
    assert b'class="brand-name"' in response.data


def test_static_styles_and_favorites_script_are_available(monkeypatch, tmp_path):
    client = make_client(monkeypatch, tmp_path)

    stylesheet = client.get("/static/style.css")
    favorites_script = client.get("/static/favorites.js")

    assert stylesheet.status_code == 200
    assert b".site-header" in stylesheet.data
    assert favorites_script.status_code == 200
    assert b"mineshield:favorites" in favorites_script.data


def test_history_page_shows_server_history(monkeypatch, tmp_path):
    client = make_client(monkeypatch, tmp_path)

    response = client.get("/history")

    assert response.status_code == 200
    assert "история игроков".encode() in response.data


def test_season_page_shows_history_and_players(monkeypatch, tmp_path):
    client = make_client(monkeypatch, tmp_path)

    response = client.get("/seasons/4")

    assert response.status_code == 200
    assert "события 4 сезона".encode() in response.data
    assert "Луна".encode() in response.data


def test_player_search_is_case_insensitive(monkeypatch, tmp_path):
    client = make_client(monkeypatch, tmp_path)

    response = client.get("/players?q=ЛУНА")

    assert response.status_code == 200
    assert (
        b'placeholder="' + "Например, Moddychat".encode() + b'"'
    ) in response.data
    assert "Луна".encode() in response.data
    assert "Редстоун".encode() not in response.data


def test_player_profile_and_missing_page(monkeypatch, tmp_path):
    client = make_client(monkeypatch, tmp_path)
    player = mineshield.get_players("Луна")[0]

    profile = client.get(f"/players/{player['id']}")
    missing = client.get("/players/9999")

    assert profile.status_code == 200
    assert "Исследует мир".encode() in profile.data
    assert missing.status_code == 404


def test_favorites_page_shows_players_and_storage_notice(monkeypatch, tmp_path):
    client = make_client(monkeypatch, tmp_path)

    response = client.get("/favorites")

    assert response.status_code == 200
    assert "Избранные".encode() in response.data
    assert "Луна".encode() in response.data
    assert b'data-favorite-player-card="1"' in response.data
    assert b'data-favorites-grid' in response.data
    assert b"favorites.js" in response.data
    assert "не требует аккаунта".encode() in response.data


def test_favorites_page_includes_all_players(monkeypatch, tmp_path):
    client = make_client(monkeypatch, tmp_path)
    connection = mineshield.connect_db()
    connection.executemany(
        "INSERT INTO players (name, season_id) VALUES (?, ?)",
        [(f"Игрок {index}", 1) for index in range(25)],
    )
    connection.commit()
    connection.close()

    response = client.get("/favorites")

    assert len(mineshield.get_players()) == 28
    assert b'data-favorite-player-card="28"' in response.data


def test_favorite_toggle_is_available_from_search_and_profile(monkeypatch, tmp_path):
    client = make_client(monkeypatch, tmp_path)
    player = mineshield.get_players("Луна")[0]

    search = client.get("/players")
    profile = client.get(f"/players/{player['id']}")
    season = client.get("/seasons/4")

    assert b'data-favorite-toggle="1"' in search.data
    assert b'data-favorite-toggle="1"' in profile.data
    assert b'data-favorite-toggle="1"' in season.data


def test_anonymous_favorites_sync_to_server_and_require_csrf(
    monkeypatch, tmp_path
):
    client = make_client(monkeypatch, tmp_path)
    client.get("/players")
    visitor_cookie = client.get_cookie("mineshield_visitor")
    assert visitor_cookie is not None

    missing_csrf = client.post(
        "/api/favorites/sync",
        json={"favorite_ids": [1]},
    )
    assert missing_csrf.status_code == 400

    response = post_json_as(
        client,
        "/api/favorites/sync",
        {"favorite_ids": ["1", "999"]},
    )

    assert response.status_code == 200
    assert response.json == {"changed": True, "favorite_ids": [1]}
    connection = mineshield.connect_db()
    try:
        saved = connection.execute(
            "SELECT player_id FROM visitor_favorites"
        ).fetchall()
    finally:
        connection.close()
    assert [row["player_id"] for row in saved] == [1]
    assert client.get_cookie("mineshield_visitor").value == visitor_cookie.value

    removed = post_json_as(
        client,
        "/api/favorites/sync",
        {"favorite_ids": []},
    )
    assert removed.status_code == 200
    assert removed.json == {"changed": True, "favorite_ids": []}


def test_favorite_sync_rejects_malformed_input(monkeypatch, tmp_path):
    client = make_client(monkeypatch, tmp_path)

    response = post_json_as(
        client,
        "/api/favorites/sync",
        {"favorite_ids": [True]},
    )

    assert response.status_code == 400
    assert b"positive integers" in response.data


def test_posts_expire_after_seven_days_and_cleanup_is_protected(monkeypatch, tmp_path):
    subscriber = make_client(monkeypatch, tmp_path)
    monkeypatch.setattr(
        mineshield, "post_expiration_cutoff", lambda: "2026-01-01 12:00:00.000000"
    )
    monkeypatch.setenv("CRON_SECRET", "test-cleanup-secret")
    post_json_as(subscriber, "/api/favorites/sync", {"favorite_ids": [1]})

    connection = mineshield.connect_db()
    try:
        connection.executemany(
            """
            INSERT INTO announcements (id, player_id, text, created_at)
            VALUES (?, 1, ?, ?)
            """,
            [
                (10, "new post", "2026-01-01 12:00:00.000001"),
                (11, "boundary post", "2026-01-01 12:00:00.000000"),
                (12, "old post", "2026-01-01 11:59:59.999999"),
            ],
        )
        connection.commit()
    finally:
        connection.close()

    feed = subscriber.get("/messages")
    assert b"new post" in feed.data
    assert b"boundary post" not in feed.data
    assert b"old post" not in feed.data
    assert subscriber.get("/internal/cleanup-posts").status_code == 401
    assert subscriber.get(
        "/internal/cleanup-posts", headers={"Authorization": "Bearer wrong"}
    ).status_code == 401
    monkeypatch.delenv("CRON_SECRET")
    assert subscriber.get(
        "/internal/cleanup-posts",
        headers={"Authorization": "Bearer test-cleanup-secret"},
    ).status_code == 401
    monkeypatch.setenv("CRON_SECRET", "test-cleanup-secret")
    cleaned = subscriber.get(
        "/internal/cleanup-posts",
        headers={"Authorization": "Bearer test-cleanup-secret"},
    )
    assert cleaned.status_code == 200
    assert cleaned.json == {"deleted": 2}

    connection = mineshield.connect_db()
    try:
        remaining = connection.execute(
            "SELECT id FROM announcements ORDER BY id"
        ).fetchall()
    finally:
        connection.close()
    assert [row["id"] for row in remaining] == [10]


def test_post_expiration_cutoff_is_seven_days_in_utc(monkeypatch):
    class FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 1, 8, 12, 0, tzinfo=timezone.utc)

    monkeypatch.setattr(mineshield, "datetime", FrozenDateTime)
    assert mineshield.post_expiration_cutoff() == "2026-01-01 12:00:00.000000"


def test_image_rejects_excessive_dimensions(monkeypatch):
    monkeypatch.setattr(player_images, "MAX_PIXELS", 99)
    image = io.BytesIO()
    Image.new("RGB", (10, 10), "red").save(image, format="PNG")
    image.seek(0)
    with pytest.raises(ValueError):
        player_images.prepare_image(image)


def test_player_image_upload_replace_display_and_delete(monkeypatch, tmp_path):
    client = make_client(monkeypatch, tmp_path)
    objects = {}

    class Storage:
        def put_object(self, **args):
            objects[args["Key"]] = args["Body"]

        def get_object(self, **args):
            return {"Body": io.BytesIO(objects[args["Key"]])}

        def delete_object(self, **args):
            objects.pop(args["Key"], None)

    monkeypatch.setattr(player_images, "storage_client", Storage)
    connection = mineshield.connect_db()
    connection.execute(
        "INSERT INTO accounts (username, password, role) VALUES (?, ?, ?)",
        ("player-one", "not-used", "player"),
    )
    connection.execute(
        "UPDATE players SET linked_account = ? WHERE id = ?", ("player-one", 1)
    )
    connection.commit()
    connection.close()

    with client.session_transaction() as browser_session:
        browser_session["username"] = "player-one"
        browser_session["csrf_token"] = "test-token"

    def upload(color):
        image = io.BytesIO()
        Image.new("RGB", (20, 20), color).save(image, format="PNG")
        image.seek(0)
        return post_as(client, "/profile/image", {"image": (image, "image.png")})

    assert client.post("/profile/image").status_code == 400
    assert upload("red").status_code == 302
    first = objects["players/1.webp"]
    assert upload("blue").status_code == 302
    assert list(objects) == ["players/1.webp"]
    assert objects["players/1.webp"] != first
    image_response = client.get("/players/1/image")
    assert image_response.data == objects["players/1.webp"]
    assert image_response.headers["Cache-Control"] == "no-store"
    for path in ("/players", "/players/1", "/seasons/4", "/favorites"):
        assert b'/players/1/image' in client.get(path).data

    assert post_as(
        client, "/profile/image", {"image": (io.BytesIO(b"not an image"), "x.png")}
    ).status_code == 302
    assert objects["players/1.webp"] == image_response.data
    assert post_as(
        client, "/profile/image",
        {"image": (io.BytesIO(b"x" * (player_images.MAX_INPUT_BYTES + 1)), "x.png")},
    ).status_code == 302
    assert objects["players/1.webp"] == image_response.data

    with client.session_transaction() as browser_session:
        browser_session.clear()
    login_as_admin(client)
    assert post_as(client, "/admin/players/1/delete", {}).status_code == 302
    assert objects == {}
    assert client.get("/players/1/image").status_code == 404


def test_image_upload_requires_player_and_reports_storage_failure(monkeypatch, tmp_path):
    client = make_client(monkeypatch, tmp_path)
    assert post_as(client, "/profile/image", {}).status_code == 302
    login_as_admin(client)
    assert post_as(client, "/profile/image", {}).status_code == 403

    connection = mineshield.connect_db()
    connection.execute(
        "INSERT INTO accounts (username, password, role) VALUES (?, ?, ?)",
        ("player-one", "not-used", "player"),
    )
    connection.execute(
        "UPDATE players SET linked_account = ? WHERE id = ?", ("player-one", 1)
    )
    connection.commit()
    connection.close()
    with client.session_transaction() as browser_session:
        browser_session["username"] = "player-one"

    def fail_storage():
        raise RuntimeError("Storage unavailable")

    monkeypatch.setattr(player_images, "storage_client", fail_storage)
    image = io.BytesIO()
    Image.new("RGB", (10, 10), "red").save(image, format="PNG")
    image.seek(0)
    response = post_as(client, "/profile/image", {"image": (image, "x.png")})
    assert response.status_code == 302
    assert "Не удалось подтвердить сохранение изображения".encode() in client.get("/profile").data
    assert client.get("/players/1/image").status_code == 404


def test_reinitializing_database_preserves_existing_content(monkeypatch, tmp_path):
    make_client(monkeypatch, tmp_path)
    connection = mineshield.connect_db()
    connection.execute(
        "UPDATE server_history SET text = ? WHERE id = 1",
        ("Сохранённая история сервера",),
    )
    connection.commit()
    connection.close()

    mineshield.init_db()

    assert mineshield.get_server_history() == "Сохранённая история сервера"
    assert mineshield.get_player_count() == 3


def test_configured_admin_can_login_and_password_is_hashed(monkeypatch, tmp_path):
    client = make_client(monkeypatch, tmp_path)

    response = post_as(
        client,
        "/login",
        {"username": "admin", "password": TEST_ADMIN_PASSWORD},
    )
    connection = mineshield.connect_db()
    password = connection.execute(
        "SELECT password FROM accounts WHERE username = 'admin'"
    ).fetchone()["password"]
    connection.close()

    assert response.status_code == 302
    assert response.location == "/"
    assert password.startswith("scrypt:")
    assert "Панель".encode() in client.get("/admin").data


def test_configured_initial_admin_password_is_hashed(monkeypatch, tmp_path):
    database = tmp_path / "configured_admin.db"
    monkeypatch.setattr(mineshield, "DB_PATH", database)
    monkeypatch.setattr(mineshield, "INITIAL_ADMIN_PASSWORD", "configured-password")

    mineshield.init_db(database)

    assert mineshield.authenticate("admin", "configured-password")
    assert not mineshield.authenticate("admin", TEST_ADMIN_PASSWORD)


def test_database_without_configured_admin_password_does_not_create_admin(
    monkeypatch, tmp_path
):
    database = tmp_path / "no_admin.db"
    monkeypatch.setattr(mineshield, "DB_PATH", database)
    monkeypatch.setattr(mineshield, "INITIAL_ADMIN_PASSWORD", None)

    mineshield.init_db(database)

    assert not mineshield.authenticate("admin", "admin123")


def test_login_rejects_bad_password_and_protected_page_requires_signin(
    monkeypatch, tmp_path
):
    client = make_client(monkeypatch, tmp_path)

    response = post_as(
        client,
        "/login",
        {"username": "admin", "password": "incorrect"},
    )

    assert response.status_code == 200
    assert "Неверный логин".encode() in response.data
    protected = client.get("/admin")
    assert protected.status_code == 302
    assert protected.location == "/login"


def test_login_page_does_not_disclose_demo_credentials(monkeypatch, tmp_path):
    client = make_client(monkeypatch, tmp_path)

    response = client.get("/login")

    assert response.status_code == 200
    assert b"admin123" not in response.data
    assert b"README" not in response.data


def test_state_changes_require_csrf_token(monkeypatch, tmp_path):
    client = make_client(monkeypatch, tmp_path)
    login_as_admin(client)

    response = client.post("/admin/history", data={"text": "Forged update"})

    assert response.status_code == 400
    assert mineshield.get_server_history() != "Forged update"


def test_non_ascii_csrf_token_is_rejected(monkeypatch, tmp_path):
    client = make_client(monkeypatch, tmp_path)
    login_as_admin(client)

    response = client.post(
        "/admin/history",
        data={"csrf_token": "токен", "text": "Forged update"},
    )

    assert response.status_code == 400


def test_admin_can_create_account_card_and_edit_site_content(monkeypatch, tmp_path):
    client = make_client(monkeypatch, tmp_path)
    login_as_admin(client)

    account_response = post_as(
        client,
        "/admin/accounts",
        {"username": "player-one", "password": "player-pass-1"},
    )
    card_response = post_as(
        client,
        "/admin/players",
        {
            "name": "Участник",
            "season_id": "4",
            "status": "Активен",
            "info": "Описание",
            "linked_account": "player-one",
        },
    )
    history_response = post_as(
        client,
        "/admin/history",
        {"text": "Обновлённая летопись"},
    )

    assert account_response.status_code == 302
    assert card_response.status_code == 302
    assert history_response.status_code == 302
    assert mineshield.get_server_history() == "Обновлённая летопись"
    player = mineshield.get_linked_player("player-one")
    assert player["name"] == "Участник"


def test_player_edits_profile_publishes_announcement_and_cannot_admin(
    monkeypatch, tmp_path
):
    client = make_client(monkeypatch, tmp_path)
    login_as_admin(client)
    post_as(
        client,
        "/admin/accounts",
        {"username": "player-one", "password": "player-pass-1"},
    )
    post_as(
        client,
        "/admin/players",
        {
            "name": "Участник",
            "season_id": "4",
            "status": "Активен",
            "info": "До изменений",
            "linked_account": "player-one",
        },
    )
    with client.session_transaction() as browser_session:
        token = browser_session["csrf_token"]
    client.post("/logout", data={"csrf_token": token})

    login_response = post_as(
        client,
        "/login",
        {"username": "player-one", "password": "player-pass-1"},
    )
    assert login_response.status_code == 302
    assert client.get("/admin").status_code == 403
    profile_page = client.get("/profile")
    assert 'name="name" value="Участник"'.encode() in profile_page.data
    assert 'name="status" value="Активен"'.encode() in profile_page.data

    profile_response = post_as(
        client,
        "/profile",
        {
            "name": "Изменённый игрок",
            "status": "Строитель",
            "info": "Новое описание игрока",
        },
    )
    old_announcement_response = post_as(
        client,
        "/profile/announcement",
        {"text": "Пост до подписки"},
    )
    subscriber = mineshield.app.test_client()
    anonymous_player_page = subscriber.get("/players")
    assert anonymous_player_page.status_code == 200
    player_id = mineshield.get_linked_player("player-one")["id"]
    subscription_response = post_json_as(
        subscriber,
        "/api/favorites/sync",
        {"favorite_ids": [player_id]},
    )
    announcement_response = post_as(
        client,
        "/profile/announcement",
        {
            "text": "Сегодня начался стрим!",
            "url": "https://twitch.tv/mineshield",
        },
    )
    invalid_announcement_response = post_as(
        client,
        "/profile/announcement",
        {"text": "", "url": "javascript:alert(1)"},
    )
    home_response = client.get("/")
    messages_response = subscriber.get("/messages")
    outsider_response = mineshield.app.test_client().get("/messages")

    assert profile_response.status_code == 302
    assert old_announcement_response.status_code == 302
    assert subscription_response.status_code == 200
    assert announcement_response.status_code == 302
    assert invalid_announcement_response.status_code == 302
    updated_player = mineshield.get_linked_player("player-one")
    assert updated_player["name"] == "Изменённый игрок"
    assert updated_player["status"] == "Строитель"
    assert updated_player["info"] == "Новое описание игрока"
    assert "Сегодня начался стрим!".encode() not in home_response.data
    assert "Сегодня начался стрим!".encode() in messages_response.data
    assert b'href="https://twitch.tv/mineshield"' in messages_response.data
    assert "Пост до подписки".encode() not in messages_response.data
    assert b"javascript:alert" not in messages_response.data
    assert "Сегодня начался стрим!".encode() not in outsider_response.data


def test_player_can_create_own_card_from_profile(monkeypatch, tmp_path):
    client = make_client(monkeypatch, tmp_path)
    login_as_admin(client)
    post_as(
        client,
        "/admin/accounts",
        {"username": "new-player", "password": "player-pass-1"},
    )
    with client.session_transaction() as browser_session:
        token = browser_session["csrf_token"]
    client.post("/logout", data={"csrf_token": token})
    post_as(
        client,
        "/login",
        {"username": "new-player", "password": "player-pass-1"},
    )

    profile_page = client.get("/profile")
    assert profile_page.status_code == 200
    assert "Создать карточку игрока".encode() in profile_page.data

    invalid_response = post_as(
        client,
        "/profile",
        {"name": "", "season_id": "4", "status": "", "info": ""},
    )
    assert invalid_response.status_code == 200
    assert mineshield.get_linked_player("new-player") is None

    creation_response = post_as(
        client,
        "/profile",
        {
            "name": "Мой игрок",
            "season_id": "4",
            "status": "Строитель",
            "info": "Описание игрока",
            "linked_account": "another-player",
        },
    )

    assert creation_response.status_code == 302
    player = mineshield.get_linked_player("new-player")
    assert player["name"] == "Мой игрок"
    assert player["season_id"] == 4
    assert player["status"] == "Строитель"
    assert player["info"] == "Описание игрока"


def test_admin_can_update_season_and_player_card(monkeypatch, tmp_path):
    client = make_client(monkeypatch, tmp_path)
    login_as_admin(client)

    season_response = post_as(
        client,
        "/admin/seasons/4",
        {"history_text": "История четвёртого сезона"},
    )
    card_response = post_as(
        client,
        "/admin/players/1/update",
        {
            "name": "Новая Луна",
            "season_id": "4",
            "status": "Строитель",
            "info": "Новое описание",
        },
    )

    assert season_response.status_code == 302
    assert card_response.status_code == 302
    assert mineshield.get_seasons()[3]["history_text"] == "История четвёртого сезона"
    assert mineshield.get_players("Новая Луна")[0]["status"] == "Строитель"


def test_account_can_change_password(monkeypatch, tmp_path):
    client = make_client(monkeypatch, tmp_path)
    login_as_admin(client)
    response = post_as(
        client,
        "/account/password",
        {
            "current_password": TEST_ADMIN_PASSWORD,
            "new_password": "new-admin-pass",
            "confirmation": "new-admin-pass",
        },
    )

    assert response.status_code == 302

    with client.session_transaction() as browser_session:
        token = browser_session["csrf_token"]
    client.post("/logout", data={"csrf_token": token})

    assert post_as(
        client,
        "/login",
        {"username": "admin", "password": TEST_ADMIN_PASSWORD},
    ).status_code == 200
    assert post_as(
        client,
        "/login",
        {"username": "admin", "password": "new-admin-pass"},
    ).status_code == 302


def test_legacy_plaintext_password_is_upgraded_after_successful_login(
    monkeypatch, tmp_path
):
    make_client(monkeypatch, tmp_path)
    connection = mineshield.connect_db()
    connection.execute(
        "INSERT INTO accounts (username, password, role) VALUES (?, ?, ?)",
        ("legacy-player", "old-password", "player"),
    )
    connection.commit()
    connection.close()

    assert mineshield.authenticate("legacy-player", "old-password")
    connection = mineshield.connect_db()
    stored_password = connection.execute(
        "SELECT password FROM accounts WHERE username = ?",
        ("legacy-player",),
    ).fetchone()["password"]
    connection.close()

    assert stored_password.startswith("scrypt:")
    assert stored_password != "old-password"


def test_admin_can_delete_player_card(monkeypatch, tmp_path):
    client = make_client(monkeypatch, tmp_path)
    login_as_admin(client)

    response = post_as(client, "/admin/players/1/delete", {})

    assert response.status_code == 302
    assert mineshield.get_players("Луна") == []


def test_admin_can_reset_player_password_without_exposing_hash(monkeypatch, tmp_path):
    client = make_client(monkeypatch, tmp_path)
    login_as_admin(client)
    post_as(
        client,
        "/admin/accounts",
        {"username": "player-one", "password": "player-pass-1"},
    )

    response = post_as(
        client,
        "/admin/accounts/player-one/password",
        {
            "new_password": "updated-pass-1",
            "confirmation": "updated-pass-1",
        },
    )

    connection = mineshield.connect_db()
    stored_password = connection.execute(
        "SELECT password FROM accounts WHERE username = ?",
        ("player-one",),
    ).fetchone()["password"]
    connection.close()

    assert response.status_code == 302
    assert stored_password.startswith("scrypt:")
    assert mineshield.authenticate("player-one", "updated-pass-1")
    assert not mineshield.authenticate("player-one", "player-pass-1")
    assert b"updated-pass-1" not in client.get("/admin").data


def test_admin_can_delete_player_account_and_keep_card(monkeypatch, tmp_path):
    admin_client = make_client(monkeypatch, tmp_path)
    login_as_admin(admin_client)
    post_as(
        admin_client,
        "/admin/accounts",
        {"username": "player-one", "password": "player-pass-1"},
    )
    post_as(
        admin_client,
        "/admin/players",
        {
            "name": "Участник",
            "season_id": "4",
            "status": "Активен",
            "info": "Описание",
            "linked_account": "player-one",
        },
    )

    response = post_as(
        admin_client,
        "/admin/accounts/player-one/delete",
        {},
    )

    connection = mineshield.connect_db()
    account = connection.execute(
        "SELECT 1 FROM accounts WHERE username = ?",
        ("player-one",),
    ).fetchone()
    linked_account = connection.execute(
        "SELECT linked_account FROM players WHERE name = ?",
        ("Участник",),
    ).fetchone()["linked_account"]
    connection.close()

    assert response.status_code == 302
    assert account is None
    assert linked_account is None
    assert mineshield.get_players("Участник")


def test_admin_cannot_reset_or_delete_admin_account(monkeypatch, tmp_path):
    client = make_client(monkeypatch, tmp_path)
    login_as_admin(client)

    reset_response = post_as(
        client,
        "/admin/accounts/admin/password",
        {
            "new_password": "new-admin-pass",
            "confirmation": "new-admin-pass",
        },
    )
    delete_response = post_as(client, "/admin/accounts/admin/delete", {})

    assert reset_response.status_code == 404
    assert delete_response.status_code == 404
    assert mineshield.authenticate("admin", TEST_ADMIN_PASSWORD)
