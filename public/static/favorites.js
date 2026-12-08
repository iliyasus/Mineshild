(() => {
  const storageKey = "mineshield:favorites";
  const buttons = [...document.querySelectorAll("[data-favorite-toggle]")];
  const counters = [...document.querySelectorAll("[data-favorite-count]")];
  const status = document.querySelector("[data-favorites-status]");
  const noScriptNotice = document.querySelector("[data-favorites-no-script]");
  const favoritesGrid = document.querySelector("[data-favorites-grid]");
  const emptyState = document.querySelector("[data-favorites-empty]");
  const csrfToken = document.querySelector('meta[name="csrf-token"]')?.content;
  const messagesLink = document.querySelector('a[href="/messages"]');
  let favorites = new Set();
  let storageAvailable = true;
  let syncVersion = 0;
  let syncQueue = Promise.resolve();

  const showError = () => {
    storageAvailable = false;
    if (status) {
      status.textContent =
        "Не удалось сохранить избранное. Проверьте настройки хранилища браузера.";
      status.hidden = false;
    }
    buttons.forEach((button) => {
      button.disabled = true;
    });
  };

  const showSyncError = () => {
    if (status) {
      status.textContent =
        "Не удалось синхронизировать избранное. Проверьте подключение и повторите позже.";
      status.hidden = false;
    }
  };

  try {
    const saved = JSON.parse(window.localStorage.getItem(storageKey) || "[]");
    if (
      !Array.isArray(saved) ||
      saved.some((id) => !/^\d+$/.test(String(id)))
    ) {
      throw new TypeError("Invalid favorites data");
    }
    favorites = new Set(saved.map(String));
  } catch {
    showError();
  }

  const render = () => {
    buttons.forEach((button) => {
      const id = button.dataset.favoriteToggle;
      const active = favorites.has(id);
      const name = button.dataset.playerName || "игрока";
      button.setAttribute("aria-pressed", String(active));
      button.setAttribute(
        "aria-label",
        `${active ? "Убрать" : "Добавить"} ${name} ${active ? "из" : "в"} избранное`,
      );
      button.textContent = button.classList.contains("profile-favorite")
        ? `${active ? "★ Убрать из избранного" : "☆ Добавить в избранное"}`
        : active
          ? "★"
          : "☆";
    });

    counters.forEach((counter) => {
      counter.textContent = String(favorites.size);
    });

    if (favoritesGrid && emptyState) {
      const cards = [
        ...favoritesGrid.querySelectorAll("[data-favorite-player-card]"),
      ];
      let visibleCards = 0;
      cards.forEach((card) => {
        const visible = favorites.has(card.dataset.favoritePlayerCard);
        card.hidden = !visible;
        if (visible) visibleCards += 1;
      });
      favoritesGrid.hidden = visibleCards === 0;
      emptyState.hidden = visibleCards > 0;
    }

    if (noScriptNotice) noScriptNotice.hidden = true;
  };

  const syncFavorites = () => {
    if (!storageAvailable || !csrfToken) return Promise.resolve(false);

    const version = ++syncVersion;
    const favoriteIds = [...favorites];
    const operation = syncQueue.catch(() => false).then(async () => {
      const response = await fetch("/api/favorites/sync", {
        method: "POST",
        credentials: "same-origin",
        headers: {
          "Content-Type": "application/json",
          "X-CSRF-Token": csrfToken,
        },
        body: JSON.stringify({ favorite_ids: favoriteIds }),
      });
      if (!response.ok) throw new Error("Favorite sync failed");

      const result = await response.json();
      if (!Array.isArray(result.favorite_ids)) {
        throw new TypeError("Invalid favorite sync response");
      }

      if (version === syncVersion) {
        favorites = new Set(result.favorite_ids.map(String));
        window.localStorage.setItem(storageKey, JSON.stringify([...favorites]));
        render();
        if (status?.textContent.startsWith("Не удалось синхронизировать")) {
          status.hidden = true;
        }
        if (
          result.changed &&
          window.location.pathname === "/messages" &&
          new URLSearchParams(window.location.search).get("sync") !== "1"
        ) {
          window.location.replace("/messages?sync=1");
        }
      }
      return true;
    });

    syncQueue = operation.catch(() => {
      if (version === syncVersion) showSyncError();
      return false;
    });
    return syncQueue;
  };

  render();

  buttons.forEach((button) => {
    button.addEventListener("click", () => {
      if (!storageAvailable) return;

      const id = button.dataset.favoriteToggle;
      if (favorites.has(id)) favorites.delete(id);
      else favorites.add(id);

      try {
        window.localStorage.setItem(
          storageKey,
          JSON.stringify([...favorites]),
        );
      } catch {
        if (favorites.has(id)) favorites.delete(id);
        else favorites.add(id);
        showError();
      }

      render();
      syncFavorites();
    });
  });

  if (messagesLink) {
    messagesLink.addEventListener("click", async (event) => {
      if (!storageAvailable) return;
      event.preventDefault();
      await syncFavorites();
      window.location.assign(messagesLink.href);
    });
  }

  if (new URLSearchParams(window.location.search).get("sync") === "1") {
    window.history.replaceState(null, "", "/messages");
  }

  syncFavorites();
})();
