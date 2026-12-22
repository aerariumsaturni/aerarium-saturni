# <Hosting option>

One sentence: who this guide is for and what the result looks like.

## Requirements

Hardware or plan, operating system, disk and memory, what you need to own (domain, account),
rough monthly cost.

## Install Docker

The supported way to install Docker Engine or Docker Desktop on this host, with the command to
check it works (`docker compose version`).

## Clone and configure

Clone the repository, create `.env` from `.env.example`
(see [configuration](../configuration.md)), and lock the file down as the safety baseline asks.

## Start

Start the stack with `docker compose up -d` and check that every service is healthy.

## Remote access without public exposure

How to reach the dashboard from your phone or laptop without opening a port to the internet:
a VPN, or a reverse proxy with TLS and authentication. Show the exact steps and how to test.

## Backups and restore

Where backups go, how they leave the machine encrypted, how to restore one, and how to check
that a restore works.

## Updates

`git pull` and `docker compose up -d --build`, plus anything specific to this host.

## Troubleshooting

The failures you met while writing the guide, each with its symptom and its fix.
