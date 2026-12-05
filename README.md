# Arya Auto Posting Bot

Upload or forward a file into one Telegram source channel. Arya queues the file, matches its filename against TMDB, chooses a destination, creates a download link and posts a formatted caption with artwork. It keeps the original Telegram file reference, so the posting process transfers no media bytes.

Python 3.11+, aiogram 3, async SQLAlchemy, PostgreSQL, SQLite, httpx and optional Redis. PostgreSQL is the production queue. Redis caches TMDB responses for one hour when configured.

## 1. Create and configure the bot

1. Create a bot with [@BotFather](https://t.me/BotFather). Keep its token private.
2. Get a [TMDB API Read Access Token or v3 API key](https://developer.themoviedb.org/docs/authentication-application). Review [TMDB attribution and usage terms](https://developer.themoviedb.org/docs/faq) for your deployment.
3. Copy `.env.example` to `.env`. Fill in `BOT_TOKEN`, `TMDB_API_KEY` and `ADMIN_IDS` (comma-separated numeric Telegram user IDs). Enable a screen lock and protect the admin accounts as you would any account with channel posting permissions.
4. Add Arya as an administrator in the source channel. Add Arya as an administrator with **Post Messages** permission in each destination channel.
5. Optionally seed `SOURCE_CHANNEL_ID` using the signed Bot API channel ID, such as `-1001234567890`. For a private channel, copy a message link such as `https://t.me/c/1234567890/42` and prefix its channel component with `-100`. The authorized admin can also set it from the bot with `/source -1001234567890`.

The database persists Telegram settings after the first start. The source ID, automatic posting flag and shortener fields in `.env` seed an empty database. Change those settings after initialization in Telegram. Admin IDs and external integration credentials come from the environment on each start. `API_ID` and `API_HASH` are reserved and unused because the app uses the Telegram Bot API.

## 2. Run locally with SQLite

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m bot
```

Leave `DATABASE_URL` empty or set `sqlite+aiosqlite:///arya.db`. The bot initializes the schema on startup. Run one process against the local SQLite file. To switch to PostgreSQL locally, create a database and a role that owns it, then set an async URL such as `postgresql+asyncpg://arya:URL_ENCODED_PASSWORD@localhost:5432/arya`. For an SSL-requiring database, use the connection settings from your provider, including `?ssl=require` when applicable.

## 3. Deploy with Docker Compose

1. Install Docker Engine and the [Compose plugin](https://docs.docker.com/compose/install/) on your VPS.
2. Clone your repository onto the VPS and configure `.env` there. Leave `DATABASE_URL` empty for the included database. Set `POSTGRES_PASSWORD` to a strong URL-safe password. For a password with reserved URL characters, set an explicit `DATABASE_URL` with the password URL-encoded and keep the raw password in `POSTGRES_PASSWORD`.
3. Start the services and check the logs.

```bash
chmod 600 .env
docker compose config --quiet
docker compose up -d --build
docker compose logs --tail=100 -f bot
```

Compose keeps PostgreSQL data in a named volume and waits for database readiness. Telegram long polling needs outbound connections to Telegram and TMDB, plus any enabled providers. No inbound public port is required. Run one bot process per Telegram token and use a separate database for each bot. Use a direct PostgreSQL connection or a session-mode proxy with advisory-lock support. If the token already has a webhook, clear it through the existing integration before starting Arya. Stop a local instance before starting the same token on the VPS.

To enable the internal Compose Redis service, set `REDIS_URL=redis://redis:6379/0` in `.env`, then run `docker compose --profile cache up -d --build`. PostgreSQL remains the source of truth during cache failure or restart.

### GitHub setup and VPS updates

1. Create an empty private repository on GitHub. From the extracted project directory run:

```bash
git init -b main
git add .
git status --short
git commit -m "Add Arya Auto Posting Bot"
git remote add origin git@github.com:YOUR_ACCOUNT/arya-auto-posting-bot.git
git push -u origin main
```

2. Check GitHub Actions for the Python 3.11 and 3.12 test matrix. CI runs PostgreSQL 16 and SQLite tests using isolated test schemas.
3. On the VPS, configure a deploy key or other authorized GitHub access, clone the repo and follow the Compose steps above. To roll out updates:

```bash
git pull --ff-only
docker compose up -d --build
docker compose logs --tail=100 bot
```

Back up PostgreSQL before upgrades. For the included database, run `docker compose exec -T db sh -c 'pg_dump -Fc -U "$POSTGRES_USER" "$POSTGRES_DB"' > arya.dump` and store the dump privately. Keep `.env` out of commits and backup files containing credentials out of the repository. First-run schema creation provisions an empty database. Future schema changes require a versioned migration before rollout.

## 4. Configure channels and run a smoke test

Open a private chat with Arya using an account in `ADMIN_IDS`, then send:

```text
/start
/source -1001234567890
/route hollywood -1009876543210
/route indian -1005555555555
/route series -1004444444444
/settings
```

Use your actual channel IDs. Upload a file you can distribute, giving it a clear title and release year, such as `Example Film (2024).mkv`. Verify `/recent`, open the destination post, click **Download Now**, and confirm the bot sends the original media. Forward the same file again and confirm the destination still has one post. Try a different file with an ambiguous title to exercise `/review` and `/match`. Once an external File Store or shortener is configured, retry the smoke test with a new source file and click the posted link in Telegram.

### Routing and review

| Category | Routing rule |
|---|---|
| `anime` | Animation with Japanese language or Japanese production origin |
| `cartoons` | Other animation |
| `series` | Other TV series |
| `telugu`, `tamil`, `hindi` | Movies in those original languages |
| `indian` | Other Indian films, with language used when origin is unavailable |
| `hollywood` | US films, with English used as a fallback when origin is unavailable |
| `other` | Other films or files assigned by an admin |

A language-specific route falls back to `indian` when its destination is unset and both categories are enabled. A disabled category or missing route parks the file in `waiting`. You can route multiple categories into one destination. Changing the source affects new uploads. Existing queue items keep their original source references.

The original filename is the primary match input. Unnamed media can use the first caption line. Common patterns include `Title (2024)`, `Title.S02E05`, `Title 2x05` and `[Group] Anime - 07 [1080p]`. Anime absolute episode numbers leave the season unset. Ambiguous titles, weak matches, multi-episode filenames and unrecognized documents go to review. Categories describe TMDB metadata and do not verify file contents. TMDB supplies artwork and metadata, including the IMDb ID when available.

## 5. Telegram admin commands

| Commands | Use |
|---|---|
| `/start`, `/help` | Open the admin menu or command help |
| `/settings`, `/status`, `/stats` | View posting controls, queue state and counts |
| `/automatic on\|off` | Toggle publishing while continuing to ingest source files |
| `/channels`, `/source -100…` | View channels or select a source |
| `/route CATEGORY -100…`, `/route CATEGORY remove` | Change or remove the destination |
| `/category CATEGORY on\|off` | Enable or pause a category |
| `/template`, `/caption TEXT`, `/images auto\|poster\|off` | Inspect or edit the template |
| `/settemplate JSON`, `/settemplate reset` | Set or restore the entire template |
| `/shortener`, `/setshortener on\|off`, `/setshortener JSON` | Inspect and update shortening |
| `/recent`, `/review`, `/errors`, `/file ID` | Inspect files, matches and failures |
| `/match ID movie TMDB_ID` | Choose the correct movie |
| `/match ID tv TMDB_ID [SEASON [EPISODE]]` | Choose the correct series and optionally correct season and episode |
| `/classify ID CATEGORY [filename]` | Override the route. Add `filename` to approve a post with filename-only metadata |
| `/retry ID` | Requeue a failed or waiting item |
| `/resolve ID posted MESSAGE_ID` | If already posted, record the Telegram destination message ID |
| `/resolve ID resend` | After confirming absence in the destination, requeue an uncertain send |

Only configured admin IDs may use these commands in private chats. Downloads from published File Store links are available to whoever has the link.

### Template example

`/template` returns the current JSON. To edit the entire template, paste `/settemplate` followed by JSON such as:

```json
{
  "caption": "🎬 {title} ({year})\n🌐 {language}\n🎭 {genre}\n📺 S{season} E{episode}\n\nMetadata and artwork from TMDB.",
  "images": "auto",
  "buttons": [
    {"kind": "download", "text": "📥 Download Now"},
    {"kind": "direct", "text": "🔗 Direct File Link"}
  ]
}
```

Fields are `title`, `year`, `language`, `genre`, `category`, `season`, `episode`, `overview`, `tmdb_id`, `imdb_id`, `file_name`, `file_size` and `file_format`. Missing values render as an em dash. Caption text uses plain text and Telegram's caption/message length limits. Use `{{` and `}}` for literal braces. `auto` tries backdrop, poster, then text. `poster` tries the portrait image then text. `off` sends text.

Button order follows the array. `download` is required. `direct` is shown only when the File Store provider supplies an approved HTTPS download URL. To include an unshortened Telegram link alongside the main button, add `{"kind":"original","text":"Open in Telegram"}`.

## 6. File Store integration

| Mode | How files are accessed |
|---|---|
| `internal` (default) | Arya creates a random Telegram start token and sends the same Telegram file ID to the user’s private chat. Works without an external service. |
| `api` | An authenticated registration endpoint on the external provider receives a source reference and returns a Telegram deep link. |
| `deep_link` | Arya applies a documented external start-payload format to the source reference. Use it with a bot that already resolves those messages. |

Telegram file IDs are bot-specific. A separate File Store Bot needs its own way to read, index or copy the source message, such as a shared source channel monitored by that integration. If the provider uses a separate registry, use `api` mode. Arya never uploads a file to another bot by trying to chat with it.

### API registration contract

Set `FILE_STORE_MODE=api`, `FILE_STORE_BOT_USERNAME`, `FILE_STORE_API_URL` and `FILE_STORE_API_KEY`. The HTTPS endpoint receives a JSON `POST` with `Authorization: Bearer <key>` and a deterministic `Idempotency-Key` header. The provider must honor that key and return the same link for repeated registration attempts, including retries after timeouts.

```json
{
  "source_chat_id": -1001234567890,
  "source_message_id": 42,
  "file_unique_id": "telegram-file-unique-id",
  "file_name": "Example Film (2024).mkv",
  "file_size": 123456,
  "mime_type": "video/x-matroska",
  "media_type": "document"
}
```

Example response:

```json
{
  "url": "https://t.me/YourFileStoreBot?start=file_8den",
  "direct_url": "https://downloads.example.com/files/8den"
}
```

`FILE_STORE_RESPONSE_PATH` defaults to `url`. `FILE_STORE_DIRECT_RESPONSE_PATH` defaults to `direct_url`. Both accept dot-separated keys and list indexes, such as `data.links.0.url`. To expose direct links, list the expected download hosts in `FILE_STORE_DIRECT_HOSTS`. Use stable or deliberately expiring URLs appropriate for public channel posts. Arya does not expose Telegram Bot API token-bearing file URLs. Providers with other authentication or request formats can implement the `FileStore` protocol in `services/file_store.py` and select the implementation in `build_store`.

For `deep_link`, set `FILE_STORE_MODE=deep_link`, `FILE_STORE_BOT_USERNAME` and `FILE_STORE_START_TEMPLATE`. For a bot that documents a source-based payload, use its exact format, for example `file_{chat_id}_{message_id}`. The allowed placeholders are `{chat_id}` and `{message_id}`, and the latter is required. Check that your provider supports this format before enabling the adapter. Cached registrations are reused for retries. Changing provider configuration applies to queued posts. Links already published remain as posted.

## 7. Optional shortener

1. Set `SHORTENER_API_URL` and `SHORTENER_WEBSITE_URL` in `.env`, or add their hosts to `SHORTENER_ALLOWED_API_HOSTS` and `SHORTENER_ALLOWED_WEBSITE_HOSTS` and configure URLs from Telegram. Use trusted HTTPS providers.
2. Set `SHORTENER_API_KEY` in `.env` when the provider requires a key. The key stays in the environment. Restart after changing it.
3. Match the provider’s fields, then enable it through `/setshortener on`.

```text
/setshortener {"method":"POST","encoding":"json","url_field":"url","response_path":"data.short_url","key_header":"Authorization"}
```

Supports `POST` with JSON or form data and `GET` with the original URL in a query parameter. `Authorization` sends a Bearer token. Other permitted key headers receive the raw value. The response must contain an HTTPS URL on the configured website hostname. Arya checks an HTTP redirect chain on that hostname and accepts it when it reaches the original File Store link. A provider with a JavaScript/interstitial page or a redirect to another domain falls back to the original link. Failures are recorded in `/errors`. Turning off shortening uses the original URL for future posts.

## 8. Reliability and operations

- A unique database constraint deduplicates Telegram’s file unique ID. Separately encoded versions may have different Telegram IDs. Restarting Arya preserves duplicate detection, destination message IDs, pending work and file access links.
- PostgreSQL claims use row locks. A PostgreSQL advisory lock and a health check keep one instance responsible for polling and recovering the queue. The bot confirms source updates after the database write commits. Telegram retains pending Bot API updates for a limited time, so an extended outage or removal from the source channel can require forwarding missed files again.
- Workers retry transient TMDB and File Store failures and definite Telegram rate limits with bounded backoff. Permission errors, invalid templates and other actionable failures appear in the admin tools.
- A timeout or crash during Telegram delivery can leave the result unknown. Check `/file ID` and the recorded destination, then reconcile it with `/resolve`. Release a resend only after checking the destination. Pausing automatic posting can leave an already in-flight send completing.
- For external File Stores, keep source access and provider records intact. For internal mode, retain the database and the same Bot API identity to preserve existing download links.
- Use the bot’s `/about` for metadata credits and display an [approved TMDB logo](https://www.themoviedb.org/about/logos-attribution) in the deployment's credits area per your TMDB terms.

## 9. Run the tests

```bash
python -m pip install -r requirements-dev.txt
python -m pytest -q
```

Set `ARYA_TEST_POSTGRES_URL` to run the production database cases as well. Supply a separate test database with permission to create and drop isolated test schemas. Telegram, File Store, TMDB and shortener calls in the suite use controlled test responses. The smoke test in section 4 uses your real credentials and channels.
