# Telegram Channel Aggregator

[![Deploy Telegram Channel Aggregator](https://github.com/Kroks4502/tg_ch_aggregator/actions/workflows/deploy.yml/badge.svg)](https://github.com/Kroks4502/tg_ch_aggregator/actions/workflows/deploy.yml)
[![Automated checks](https://github.com/Kroks4502/tg_ch_aggregator/actions/workflows/unit-tests.yml/badge.svg)](https://github.com/Kroks4502/tg_ch_aggregator/actions/workflows/unit-tests.yml)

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

- Docker 24.0.0 or higher, Docker Compose 2.25.0 or higher, and `make`
- `uv` and Python 3.14 or higher for local lint and pre-commit checks
- Telegram API credentials

### Telegram App Setup

To set up your Telegram bot and obtain necessary credentials, follow these steps:
1. **Get Telegram Bot Token**: Create a new bot using [@BotFather](https://t.me/BotFather) on Telegram to obtain your `BOT_TOKEN`.
2. **Creating your Telegram Application**: Follow the instructions on [Telegram Core](https://core.telegram.org/api/obtaining_api_id) to get your `API_ID` and `API_HASH`.

### Quick Start Development

Run these commands from the repository root. On the first setup, copy the environment template:

```bash
cp .env.template .env
```

If `.env` already exists, edit it in place. Fill in `TELEGRAM_API_ID`, `TELEGRAM_API_HASH`, and `TELEGRAM_BOT_TOKEN`.
Keep `POSTGRES_HOST=postgres` and `POSTGRES_PORT=5432` for the PostgreSQL service in development Compose. Use a
separate bot token if production is already polling Telegram.

**Bot menus and commands.** Set `DEVELOP_MODE=bot` in `.env` and run:

```bash
make start
```

This mode runs without a Telethon session and skips userbot and scheduler tasks.

**Full aggregator.** Set `DEVELOP_MODE=1` in `.env`. On the first run, or if `sessions/telethon-user.session`
is missing, create a session. Enter your phone number, Telegram confirmation code, and two-step verification
password if enabled.

```bash
make create-session
make start
```

In both modes, `make start` builds the backend, starts PostgreSQL, and applies database migrations during startup.
To watch backend logs, run:

```bash
docker compose --env-file .env -f docker/docker-compose.dev.yml logs -f backend
```

| Command | Purpose |
| --- | --- |
| `make` | List available targets |
| `make stop` | Stop development containers and keep their data |
| `make lint` | Run Ruff lint and formatting checks |
| `make pre-commit` | Run the configured hooks on all tracked files. Hooks may apply fixes. |
| `make test-integration` | Run PostgreSQL integration tests with simulated Telegram clients |
| `make test-forwarding` | Run the live Telegram forwarding smoke tests with settings from `.env` |

#### Telegram smoke tests

Start the full development stack with `make start` and `DEVELOP_MODE=1`. Set the two test channel IDs in `-100…`
format and set `TEST_TELEGRAM_BOT_TOKEN` to a dedicated Bot API bot. Give it permission to post in the source and
edit in the destination. The backend's Telethon account also needs access to the source and permission to publish,
edit and delete its posts in the destination.

Run `make prepare-test-forwarding` once to create the test category and source in the local development database.
It reuses an existing route that matches the configuration and rejects a conflicting source. If you just created
the route while the backend was running, restart the backend to refresh its source cache. Then run
`make test-forwarding`. The local smoke commands check that the backend is running, then verify channel permissions and the route before posting. Post-deploy CI
runs the same forwarding smoke tests only when the repository variable `RUN_TELEGRAM_SMOKE_TESTS=true`
is set and deployment succeeded. Configure the three `TEST_TELEGRAM_*` forwarding secrets in GitHub and set up
the route in dedicated test channels first. The smoke tests check the bot's access and polling before they publish.
If a check fails, the smoke job reports a failure without rolling back the deployment.

Run `make test-forwarding-menu` to exercise **Add source** and **Check post**. Set
`TEST_TELEGRAM_APP_BOT_USERNAME` to the running application bot and `TEST_TELEGRAM_USER_SESSION` to a separate,
authorized Telethon session. Its account needs access to both test channels and administrator rights in the
application. Put the test category on the first page of **Categories**. When the session is configured, the
forwarding smoke tests also use it to verify deletion by reading the destination message.

#### Test forwarding with PostgreSQL

Set `TEST_POSTGRES_URL` to an async SQLAlchemy URL such as
`postgresql+asyncpg://test:test@127.0.0.1:5432/test_forwarding` and run `make test-integration`.
The database user needs permission to create schemas. The test creates a temporary schema, applies Alembic
migrations and verifies message history after publishing, editing and deleting with a simulated Telegram client.
The schema is dropped at the end. On pull requests and before deployment, CI runs Ruff, unit tests and integration tests in sequence. The integration job uses its own
PostgreSQL 18 service. All three jobs must pass before the deploy workflow builds and publishes an image.

#### Generate load in a test channel

Run the load script with a separate Telegram account that can post, edit, and delete its messages in the test source.
It reuses `sessions/flood_telethon.session` by default and prompts for authorization on the first run.

```bash
uv run --locked --env-file .env tests/load/telegram_flood.py \
  --chat @test_source --count 12 --concurrency 3 --interval 1 --action-delay 3
```

Each cycle publishes text, a photo, a two-photo album, and a poll. It then edits the text and the photo and album
captions (including both album photos), closes the poll, and deletes the posts it created. By default it
deletes the first photo separately and waits `--action-delay` seconds before cleaning up the second. Use
`--album-delete all` to delete both photos in a single request. `--count` is the total number of cycles and
`--concurrency` caps the number running at once through the same Telegram session. `--interval` applies within
each cycle. Posts to the source are sent one at a time so concurrent cycles cannot interleave the photos of an album.
Use `--chat=-100…`
for a private test channel and `--publish-only` to leave fresh posts for the unread-message recovery test.
The script logs source message IDs. The aggregator forwards native polls even when rewrite mode is enabled.

### Upgrading an existing PostgreSQL volume to 18

The dev and standalone Compose configurations use `postgres:18-alpine` and mount the data volume at
`/var/lib/postgresql`. For an existing PostgreSQL 15 volume, take a logical backup while PostgreSQL 15
is still running, then restore it into a fresh PostgreSQL 18 volume or use `pg_upgrade`. Keep the old
volume until the migrated database is verified. Alembic handles the application schema after the database
upgrade. The production Compose configuration uses the external PostgreSQL instance.

### Telegram forwarding queue

Live Telegram events and the unread scan write to a single PostgreSQL table,
`telegram_outbox`. It stores each event and its delivery state. The forwarding worker
claims all pending parts of an album together and publishes, edits and deletes messages. The unread scan reads each
dialog oldest first and writes batches of up to 100 messages, keeping each album
together. After a successful scan, PostgreSQL releases the batches for delivery
in chronological order across sources. Read acknowledgements are staged with the
corresponding dialog ranges.
The worker acknowledges the range once its queued publications have finished or
been durably set aside for reconciliation.

The worker resumes commands interrupted before sending. If it stops after starting
a Telegram mutation, the command moves to `reconcile` for manual verification.
Additional parts of an album already processed are also held for reconciliation.
Reposts wait while the original publication requires reconciliation, including old
history entries marked `publication_pending`. New attempts track delivery in the
queue and write publication history after Telegram returns the outcome.
Check the source and destination before deciding how to resolve the command.
Finished queue entries are kept for seven days. Edits waiting for a missing
source message expire after one day. Cleanup leaves active and reconciliation entries
in place.

### Deployment

**Docker Compose variants:**

| File | When to use |
|------|-------------|
| `docker/docker-compose.prod.yml` | Deploy on [vps-platform](https://github.com/nzvekov/vps-platform) — uses shared Postgres on the `platform` Docker network |
| `docker/docker-compose.full.yml` | Standalone deploy with its own Postgres — fallback for a plain VPS without vps-platform |
| `docker/docker-compose.dev.yml` | Local development |

#### Menu conversation state

Set `FSM_STORAGE=memory` (default) for a local or standalone deployment. To use the shared Redis
service on vps-platform, reserve a Redis database in the platform's app registry and obtain app
credentials. Set the GitHub Actions repository variable `APP_FSM_STORAGE=redis` and secret
`APP_REDIS_URL` to a URL in the form `redis://<user>:<password>@redis:6379/<db>`.
For a manual Compose deployment, use `FSM_STORAGE` and `REDIS_URL` in the deployment environment.

`FSM_TTL_SECONDS` defaults to `3600` and accepts a positive integer. For CI deployment use
`APP_FSM_TTL_SECONDS` to override it. The timeout starts separately when the bot writes the
state or its data. After expiration, reopen the menu action to start a fresh conversation.
Memory storage resets whenever the bot restarts. With Redis, conversations can resume after a bot
restart if their keys are still available. The deploy checks the configured storage before
replacing the running backend.

#### Deploy with GitHub Actions

The CI workflow uses `docker-compose.prod.yml` by default.
Pushes and manual runs can deploy from `main` or from a release branch named `deploy/<release>`.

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

   For a database managed by Yoyo, apply all migrations through `022-add-source-is-deleted` from the previous release before deployment. Alembic checks the Yoyo migration records before stamping the baseline. On an empty database, Alembic creates the schema directly.

5. **Deploy**

   Run or rerun the workflow “[Deploy Telegram Channel Aggregator](.github/workflows/deploy.yml)”.

   If the Telethon session is missing or fails validation, the **Deploy to server** step waits up to
   10 minutes. When the workflow log asks for authorization, SSH into the deploy server and attach
   to the setup container. Prefix the command with `sudo` if needed.

   ```shell
   docker attach tg_ch_aggregator-create_sessions-1
   ```

   Enter the userbot account's phone number, Telegram code, and two-step verification password if
   enabled. The setup container uses the deployment credentials and stores `telethon-user.session`
   in the shared session volume.

   After authorization completes, the workflow verifies the saved session before replacing the backend.
   If the timeout expires or verification fails, rerun the workflow. A valid session allows later deploys
   to proceed without manual input.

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
