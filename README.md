# SAIG Discord Bot

A Discord bot for student registration, student data lookup, payment tracking, and bank-slip verification. It runs with Docker Compose and uses Google Sheets for storage.

## Requirements

- Docker with the Compose plugin
- A Discord application and bot
- A Google Cloud service account with access to the required spreadsheets
- A Thunder API key for bank-slip verification

## Create and invite the Discord bot

1. Create an application in the [Discord Developer Portal](https://discord.com/developers/applications), then add a bot under **Bot**.
2. Copy the bot token. Treat it as a secret.
3. Under **OAuth2 → URL Generator**, select the `bot` and `applications.commands` scopes.
4. Grant these bot permissions:
   - View Channels
   - Send Messages
   - Embed Links
   - Attach Files
5. Open the generated URL and add the bot to your server.
6. Enable Developer Mode in Discord, right-click the server, and select **Copy Server ID**. This is the `GUILD_ID` below.

Do not grant Administrator. The bot posts command audit messages in the channel where a command is used and sends a payment QR image, so it needs the channel permissions listed above. Users also need permission to use application commands in the channels where they use the bot.

## Set up Google Sheets access

1. In Google Cloud, create a project and a service account.
2. Enable the Google Sheets API and Google Drive API for the project.
3. Create a JSON key for the service account and save it in this project directory as `credentials.json`. Do not commit or share the key.
4. Share both the SAIG spreadsheet and payment spreadsheet with the service account's `client_email` from the JSON key. Grant **Editor** access.

The SAIG spreadsheet must have:

- A first worksheet containing the source student data, including the columns `รหัสนักศึกษา` and `ชั้นปี`.
- A worksheet named `Discord Registration` whose first three columns have these headers, in order: `Discord ID`, `Discord Name`, `Student ID`.

The payment spreadsheet needs a worksheet for the current academic year, named like `2026-2027`, with these headers in row 1:

`รหัสนักศึกษา`, `July`, `August`, `September`, `October`, `December`, `January`, `February`, `March`

The bot creates a new academic-year worksheet automatically on June 15 when it runs on that date. If setting it up at another time, ensure the current year's worksheet already exists.

Spreadsheet IDs are the portions of their URLs between `/d/` and `/edit`.

## Configure environment variables

Create a `.env` file in the project directory:

```dotenv
BOT_TOKEN=your_discord_bot_token
GUILD_ID=your_discord_server_id
SAIG_SHEET_KEY=your_saig_spreadsheet_id
PAYMENT_SHEET_KEY=your_payment_spreadsheet_id
THUNDER_KEY=your_thunder_api_key
```

Keep `.env` and `credentials.json` private. Do not commit real tokens, keys, or credentials to GitHub.

## Run with Docker Compose

From the project directory, with `.env` and `credentials.json` in place, build and start the bot:

```shell
docker compose up -d --build
```

Follow the bot logs:

```shell
docker compose logs -f bot
```

Stop the bot:

```shell
docker compose down
```

Compose reads configuration from `.env` and mounts `credentials.json` into the container as a read-only file. The container restarts automatically unless stopped.

## Commands

- `/register` — link a student ID to a Discord account.
- `/data` — view your own student data; provide `student_id` to look up a student ID.
- `/pay` — submit bank-slip images for verification. Each image must be 4 MB or smaller. Requires `THUNDER_KEY`.
- `/check-payment` — check your own unpaid payments. A member with a server role named `head` can check another member.
- `/update-sheet` — add eligible students to the current payment sheet. The caller needs the Discord **Manage Server** permission.

The bot synchronizes slash commands to the server identified by `GUILD_ID`.
