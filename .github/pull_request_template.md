## What changes and why

<!-- A few sentences. Link the issue if there is one. -->

## Checklist

Every line applies to your change. The full text is in
[the contribution checklist](../docs/en/contributing/checklist.md).

- [ ] Works on macOS, Linux and Windows; no OS-specific paths or commands (user-facing commands are `docker compose ...`).
- [ ] Texts go through `core.i18n.t()`, with `en` and `it` complete.
- [ ] Docs are in `docs/en/` and mirrored in `docs/it/`.
- [ ] Every setting is registered and listed in `.env.example`.
- [ ] No secrets and no personal data, even in tests: values are invented.
- [ ] A new provider follows the provider contract.
- [ ] A new hosting option is a guide written from the template that meets the safety baseline.
- [ ] `python -m pytest` passes, and `npm test` in `web/` if the web interface changed.
- [ ] `python -m tools.leakcheck .` finds nothing.
- [ ] Docker Compose still publishes nothing outside `127.0.0.1`.
- [ ] Every commit is signed off (`git commit -s`).
