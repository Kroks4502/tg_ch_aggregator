# Telegram Channel Aggregator

[![Deploy Telegram Channel Aggregator](https://github.com/Kroks4502/tg_ch_aggregator/actions/workflows/deploy.yml/badge.svg)](https://github.com/Kroks4502/tg_ch_aggregator/actions/workflows/deploy.yml)
[![codestyle](https://github.com/Kroks4502/tg_ch_aggregator/actions/workflows/codestyle.yml/badge.svg)](https://github.com/Kroks4502/tg_ch_aggregator/actions/workflows/codestyle.yml)

[![Python][Python-badge]][Python-url]
[![Telethon][Telethon-badge]][Telethon-url]
[![Postgres][Postgres-badge]][Postgres-url]
[![Docker][Docker-badge]][Docker-url]

Create your own news feeds from Telegram channels!

## Features

- Create categories where messages from sources will be placed
- Filter messages from sources to prevent forwarding of unwanted messages by hashtags, links, text, entities (entity_type), or message types
- Forward/repost messages into categories
- Clean message texts (in reposting mode) from unwanted content
- Bot notifications based on the number of messages or matching regular expressions
- Full management of categories, sources, filters, and text cleaning via the bot

## Installation

### Prerequisites

- Docker 24.0.0 or higher
- Docker Compose 2.25.0 or higher
- PostgreSQL 14 or higher
- Python 3.14 or higher
- Telethon 1.36+
- Telegram API credentials

### Telegram App Setup

To set up your Telegram bot and obtain necessary credentials, follow these steps:
1. **Get Telegram Bot Token**: Create a new bot using [@BotFather](https://t.me/BotFather) on Telegram to obtain your `BOT_TOKEN`.
2. **Creating your Telegram Application**: Follow the instructions on [Telegram Core](https://core.telegram.org/api/obtaining_api_id) to get your `API_ID` and `API_HASH`.

### Quick Start Development

1. **Clone the Repository**

   ```bash
   git clone https://github.com/Kroks4502/tg_ch_aggregator.git
   cd tg_ch_aggregator
   ```

2. **Configure Environment Variables**

   Create a [.env](.env.template) file in the root directory with the following content:

   ```env
   # Telegram API credentials
   TELEGRAM_API_ID=
   TELEGRAM_API_HASH=
   TELEGRAM_BOT_TOKEN=
   
   # PostgreSQL credentials
   POSTGRES_DB=tgbot
   POSTGRES_USER=tgbot
   POSTGRES_PASSWORD=tgbot
   POSTGRES_HOST=postgres
   POSTGRES_PORT=5432

   # Development mode for expand logs
   # Set to 1 for only expand logs
   # Set to "bot" for start bot only (without user client)
   # Empty value for production
   DEVELOP_MODE=

   # Optional. Rows in message_history older than this many months are purged nightly (scheduler).
   # Default 6, minimum 1. Omit to use the default.
   # MESSAGE_HISTORY_RETENTION_MONTHS=6

   # Integration tests credentials
   # Bot should be added to channels as administrator
   # Recommended not to use the same bot as the main bot, because it can cause throttling
   TEST_TELEGRAM_BOT_TOKEN=
   TEST_TELEGRAM_SOURCE_CHANNEL_ID=
   TEST_TELEGRAM_AGGREGATOR_CHANNEL_ID=
   ```

3. **Create the Telegram user session (this will be interactive)**

   - Enter User phone number
   - Enter confirmation code
   - Enter two-step verification password (if it's enabled)

   ```shell
   ./docker/docker-run.dev.sh create_sessions
   ```

4. **Start the main application**

   ```shell
   ./docker/docker-run.dev.sh start
   ```

### Deployment

**Docker Compose variants:**

| File | When to use |
|------|-------------|
| `docker/docker-compose.prod.yml` | Deploy on [vps-platform](https://github.com/nzvekov/vps-platform) — uses shared Postgres on the `platform` Docker network |
| `docker/docker-compose.full.yml` | Standalone deploy with its own Postgres — fallback for a plain VPS without vps-platform |
| `docker/docker-compose.dev.yml` | Local development |

The CI workflow uses `docker-compose.prod.yml` by default.

1. **Fork the repository**

2. **Configure Secrets**

   Create secrets in the repository settings "Settings" -> "Secrets and variables" -> "Actions" -> "New repository secret":

   For deployment over SSH, generate an SSH key pair **on the server** (as the user from `DEPLOY_HOST_SSH_USER`), add the **public** key to that user's `~/.ssh/authorized_keys`, and put the **private** key (full file contents, including header/footer lines) into the GitHub secret `DEPLOY_HOST_SSH_KEY`.

   Telegram API credentials:
   - `APP_TELEGRAM_API_ID`
   - `APP_TELEGRAM_API_HASH`
   - `APP_TELEGRAM_BOT_TOKEN`

   PostgreSQL credentials:
   - `APP_POSTGRES_DB`
   - `APP_POSTGRES_USER`
   - `APP_POSTGRES_PASSWORD`
   - `APP_POSTGRES_HOST`
   - `APP_POSTGRES_PORT`

   Deployment credentials:
   - `DEPLOY_HOST`
   - `DEPLOY_HOST_SSH_USER`
   - `DEPLOY_HOST_SSH_KEY`

   Integration tests credentials:
   - `TEST_TELEGRAM_BOT_TOKEN` - bot token for integration tests (should be added to channels as administrator). Recommended not to use the same bot as the main bot, because it can cause throttling.
   - `TEST_TELEGRAM_SOURCE_CHANNEL_ID`
   - `TEST_TELEGRAM_AGGREGATOR_CHANNEL_ID`

3. **Install Docker on the server (Ubuntu)**
[Docker documentation](https://docs.docker.com/engine/install/ubuntu/)
```sh
# Add Docker's official GPG key:
sudo apt update
sudo apt install ca-certificates curl
sudo install -m 0755 -d /etc/apt/keyrings
sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
sudo chmod a+r /etc/apt/keyrings/docker.asc

# Add the repository to Apt sources:
sudo tee /etc/apt/sources.list.d/docker.sources <<EOF
Types: deb
URIs: https://download.docker.com/linux/ubuntu
Suites: $(. /etc/os-release && echo "${UBUNTU_CODENAME:-$VERSION_CODENAME}")
Components: stable
Architectures: $(dpkg --print-architecture)
Signed-By: /etc/apt/keyrings/docker.asc
EOF

sudo apt update
sudo apt install docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
```

4. **Prepare Telegram and PostgreSQL**

   Before the first Telethon deployment, authorize the userbot on the deploy server. Set `BACKEND_IMAGE` to the new image tag and provide the application environment used by Compose, including `TELEGRAM_API_ID` and `TELEGRAM_API_HASH`. The image and Compose file are published by the deploy workflow before its session check.

   ```shell
   cd /opt/tg_ch_aggregator
   docker compose -f docker/docker-compose.prod.yml run --rm create_sessions
   ```

   This creates `telethon-user.session` in the existing session volume and preserves the Pyrogram `user.session` for rollback. The aiogram bot uses `TELEGRAM_BOT_TOKEN`.

   For a database managed by Yoyo, apply all migrations through `022-add-source-is-deleted` from the previous release before deployment. Alembic checks the Yoyo migration records before stamping the baseline. On an empty database, Alembic creates the schema directly.

5. **Deploy**

   Run or rerun the workflow “[Deploy Telegram Channel Aggregator](.github/workflows/deploy.yml)”.

6. **Set up daily restart cron**

   On the deploy server, run once to restart the bot every day at 3:00 UTC:

   ```shell
   mkdir -p /opt/tg_ch_aggregator/logs
   (crontab -l 2>/dev/null | grep -v 'tg_ch_aggregator_backend'; \
     echo "0 3 * * * docker restart tg_ch_aggregator_backend >> /opt/tg_ch_aggregator/logs/cron.log 2>&1") | crontab -
   ```

7. **Check the deployment**

   ```shell
   docker ps
   docker logs
   ```

7. **SSH access on the VM**

   Configure login to the VM **by SSH key**: add the public keys of every account that should access the server to that user's `~/.ssh/authorized_keys`, then verify you can open a new SSH session with the key (keep an existing session open while testing so you are not locked out).

   **Recommendation:** after key-based login works reliably, disable password authentication:

   ```shell
   sudo nano /etc/ssh/sshd_config
   ```

   Set `PasswordAuthentication no` (ensure `PubkeyAuthentication yes` is enabled).

   ```shell
   sudo systemctl restart ssh
   ```

### Recovering an interrupted publication

The backend records a publication before calling Telegram. If the send outcome is uncertain, the logs show
`Publication needs reconciliation` with the source and message IDs, and automatic retries skip the unresolved
message or album. Locate the corresponding rows in `message_history` by `source_id` and `source_message_id`.
Rows awaiting reconciliation have `data.publication_pending` set to `true`.

Check the destination channel before clearing the flag. If Telegram accepted the publication, restore the
destination message IDs, whether the messages were rewritten, and the destination group ID for album items. If Telegram did not
publish anything, clear the flag so the next unread-message scan can retry. Verify the source is still unread
before relying on that scan.

## Contributing

Contributions are welcome! Please fork the repository and submit a pull request for any improvements or bug fixes.

## License

This project is licensed under the MIT License. See the [LICENSE](LICENSE) file for details.

[Python-url]: https://www.python.org/
[Python-badge]: https://img.shields.io/badge/python-3670A0?style=for-the-badge&logo=python&logoColor=ffdd54

[Telethon-url]: https://docs.telethon.dev/
[Telethon-badge]: https://img.shields.io/badge/Telethon-ff1709?style=for-the-badge&logo=telegram&color=bf431d

[Postgres-url]: https://www.postgresql.org/
[Postgres-badge]: https://img.shields.io/badge/postgres-%23316192.svg?style=for-the-badge&logo=postgresql&logoColor=white

[Docker-url]: https://www.docker.com/
[Docker-badge]: https://img.shields.io/badge/docker-%23316192.svg?style=for-the-badge&logo=docker&logoColor=white
