<!-- Инструкции для AI-помощников, работающих с этим проектом. -->
# AI instructions for MineShield

- Keep the existing Flask, Jinja, and SQLite architecture unless a task requires
  otherwise.
- Keep routes, templates, and static assets modular and follow existing names.
- Validate user input on the server; preserve CSRF protection on every POST.
- Never add credentials, `.env` files, local databases, or generated files to Git.
- Use `MINESHIELD_ADMIN_PASSWORD` for first-time administrator creation; do not
  add a hard-coded password or weaken the Vercel environment checks.
- Run `py -m pytest -q` after Python or template changes.
- On Vercel, SQLite lives in temporary storage and must only be treated as demo
  data; do not describe it as durable storage.
