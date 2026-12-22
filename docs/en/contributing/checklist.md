# Contribution checklist

Before you open a pull request, every line applies to your change. Reviewers use the same list.

## Platforms

- [ ] Works on **macOS, Linux and Windows**. Setup and daily use need Docker and nothing else.
- [ ] No OS-specific paths or commands in code, docs or alert texts. User-facing commands are
      `docker compose …`; provider tools run as `docker compose run --rm cli <provider> <module>`.
- [ ] Python code uses `pathlib`, `shutil`, `zoneinfo`, `tempfile`; opens text files with
      `encoding="utf-8"`; does not call OS tools through `subprocess`. `core/tests/test_portability.py`
      checks this for new code.

## Texts and docs

- [ ] Every user-facing text goes through `core.i18n.t()`. The `en` and `it` catalogs are both
      complete ([translations](translations.md)).
- [ ] Docs are in `docs/en/` and mirrored in `docs/it/`, section for section.
- [ ] New code, identifiers, comments and docs are written in English first. Much of the existing
      code still has Italian comments and names; translating a file's comments is welcome.

## Settings and secrets

- [ ] Every setting the code reads is registered with `core.settings.register` and documented
      in `.env.example`, one line each. A secret has no default.
- [ ] No secrets and no personal data anywhere: no keys or tokens, no real names, account
      numbers, IBANs, hostnames, employers, or home paths, not even in tests or fixtures.
      Use invented values.
- [ ] Error texts that reach the database, logs or notifications go through `core.redact.redact()`.

## Providers and hosting

- [ ] A new data source follows the provider contract
      ([writing a provider](../providers/writing-a-provider.md)): descriptor, settings, texts in
      `en` and `it`, `diagnose` for its known errors, tests.
- [ ] A new hosting option is a guide written from
      [the template](../hosting/_template.md), run on a clean machine, that meets the
      [safety baseline](../hosting/README.md).

## Before you push

- [ ] The full test suite passes (`python -m pytest`).
- [ ] Docker Compose still publishes nothing outside `127.0.0.1`.
