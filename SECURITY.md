# Security policy

## Supported version

Only the `main` branch is supported. Fixes land there; there are no release branches.

## Reporting a vulnerability

Report it privately through GitHub: open the **Security** tab of this repository and choose **Report a vulnerability** (private vulnerability reporting). Only the maintainers see the report. Describe what you found, the steps to reproduce it and what an attacker could do. You will get an answer in the report thread.

Please do not open a public issue for a vulnerability.

## What never goes in an issue

This software handles the keys to people's accounts. In issues, pull requests, discussions and logs you paste, never post:

- credentials, API keys, tokens or private keys;
- bank or broker statements, account numbers or IBANs;
- the content of your `.env` file.

If you pasted one by mistake, revoke it at the provider first, then edit or delete the post.

## Running it safely

The dashboard is meant to be reached over a VPN or a TLS reverse proxy with authentication, never directly from the internet. The [hosting safety baseline](docs/en/hosting/README.md) lists the rules every setup must meet.
