(() => {
  const storageKey = "mineshield:favorites";
  const buttons = [...document.querySelectorAll("[data-favorite-toggle]")];
  const counters = [...document.querySelectorAll("[data-favorite-count]")];
  const status = document.querySelector("[data-favorites-status]");
  const noScriptNotice = document.querySelector("[data-favorites-no-script]");
  const favoritesGrid = document.querySelector("[data-favorites-grid]");
  const emptyState = document.querySelector("[data-favorites-empty]");
  let favorites = new Set();
  let storageAvailable = true;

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
    });
  });
})();
