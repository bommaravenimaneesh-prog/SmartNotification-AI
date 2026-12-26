# 📢 SSC AI Notification Bot

An automated Python system that monitors the official **Staff Selection Commission (SSC)** website ([ssc.gov.in](https://ssc.gov.in/)), detects new notices, categorizes them using **Machine Learning (scikit-learn)**, and delivers notifications to your **Telegram** account.

---

## 🎯 System Architecture & Program Flow

```text
[1. Playwright Web Scraper]
      │ Visits https://ssc.gov.in/ with headless Chromium
      │ Renders dynamic Angular Notice Board, supports retries & multi-page traversal
      ▼
[2. SQLite Database & Change Detection]
      │ Compares notices against local database (notices.db) using SHA-256 fingerprints
      │ ├── First run? ───────────► Establishes baseline (0 spam alerts)
      │ ├── Content revised? ─────► Detects corrigendum/revision without duplicate rows
      │ └── Brand new notice? ────► Queues for classification & Telegram alert
      ▼
[3. Machine Learning NLP Classifier]
      │ Evaluates headline with TF-IDF + Logistic Regression
      │ Assigns category: Recruitment, Result, Exam Schedule, Answer Key, Admit Card, Syllabus, Other
      │ Includes automatic rule-based heuristic fallback if ML model is missing or corrupt
      ▼
[4. Telegram Notification Dispatcher]
      │ Formats HTML message with category tag, title, date, official portal link, and direct PDF link
      │ Sends via official Telegram Bot API (requests)
      ▼
[5. Delivery Acknowledgment]
      │ ONLY when Telegram returns success ("ok": true), marks notice as 'sent'
      │ If delivery fails, leaves as 'pending' to retry in the next cycle
```

---

## 📁 Project Structure

```text
ssc-ai-notifier/
│
├── .venv/                 # Isolated Python virtual environment (ignored by git)
├── .env                   # Private configuration with bot tokens (ignored by git)
├── .env.example           # Example template for secret keys
├── .gitignore             # Keeps credentials, virtual environment, and database out of Git
│
├── config.py              # Centralized configuration with typed validation & defaults
├── database.py            # SQLite database manager (deduplication, baseline, revisions)
├── classifier.py          # Machine learning classification logic + rule fallback
├── train_model.py         # Script to train the ML model on training_data.csv
├── scraper.py             # Browser automation scraper using Playwright for ssc.gov.in
├── telegram_bot.py        # Telegram notification sender using HTTP requests
│
├── check_telegram.py      # Manual live diagnostic script to test Telegram connection
├── check_scraper.py       # Manual live diagnostic script to verify scraping from ssc.gov.in
├── test_database.py       # Automated pytest suite for database and detection logic
├── test_classifier.py     # Automated pytest suite for ML classification and fallback
├── test_integration.py    # Automated pytest end-to-end pipeline integration suite
├── test_automated.py      # Automated pytest/unittest suite with mocked external services
│
├── main.py                # Master orchestrator tying all modules together
├── training_data.csv      # Labeled training dataset of SSC notice titles & categories
├── requirements.txt       # Dependencies (Playwright, requests, scikit-learn, pytest, etc.)
├── bot.log                # Local runtime execution log (ignored by git)
└── README.md              # Project documentation and beginner instructions
```

---

## 🚀 Installation & Setup Guide

### Step 1: Open PowerShell in Project Directory
```powershell
cd path\to\ssc-ai-notifier
```

### Step 2: Activate the Virtual Environment
```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\.venv\Scripts\Activate.ps1
```

### Step 3: Install Required Libraries
```powershell
pip install -r requirements.txt
playwright install chromium
```

### Step 4: Configure Credentials in `.env`
If you haven't already created your `.env` file, copy from `.env.example`:
```powershell
Copy-Item .env.example .env
notepad .env
```
Inside `.env`, fill in your credentials:
```env
TELEGRAM_BOT_TOKEN=your_bot_token_from_botfather
TELEGRAM_CHAT_ID=your_numeric_chat_id_from_userinfobot
CHECK_INTERVAL_SECONDS=300
```

---

## ⚙️ Configuration Reference (`config.py` & `.env`)

All settings can be adjusted in your local `.env` file:

| Setting | Default | Description |
| :--- | :---: | :--- |
| `TELEGRAM_BOT_TOKEN` | *None* | Bot token obtained from `@BotFather`. |
| `TELEGRAM_CHAT_ID` | *None* | Numeric chat ID obtained from `@userinfobot`. |
| `CHECK_INTERVAL_SECONDS` | `300` | How often to check `ssc.gov.in` (in seconds). Default: 300s (5 minutes). Hard minimum: 60s. |
| `SEND_STATUS_MESSAGES` | `true` | Maintain a single persistent Telegram status message edited after each cycle (`editMessageText`). |
| `DATABASE_PATH` | `notices.db` | Local SQLite database file path (stores both `notices` and `bot_state`). |
| `MODEL_PATH` | `ssc_classifier.joblib` | Saved machine learning pipeline file. |
| `MAX_SCRAPER_RETRIES` | `2` | Number of retries if website times out. |
| `REQUEST_TIMEOUT_SECONDS` | `45` | HTTP request timeout for Playwright and Telegram. |
| `MAX_PAGES_TO_SCRAPE` | `1` | Number of Notice Board pages to inspect. |
| `LOG_LEVEL` | `INFO` | Console & file logging verbosity (`DEBUG`, `INFO`, `WARNING`). |
| `LOG_FILE` | `bot.log` | Path for persistent execution logs. |
| `LOCK_FILE` | `bot.lock` | Single-instance lock file path. |

---

## 🏃 Running Modes

### 1. Continuous 5-Minute Monitoring (The Main Bot)
The primary mode that monitors `https://ssc.gov.in/` continuously every 5 minutes:
```powershell
python main.py
```
- **Sequential Non-Overlapping Cycles:** Each check logs its start time and completion time. The 5-minute timer starts *after* the previous check completes, ensuring checks never overlap.
- **Single Process Guarantee:** Uses native file locking (`bot.lock`) to prevent multiple conflicting monitor processes from running simultaneously.
- **Immediate Separate Alerts for New Notices:** Each new or updated SSC notice sends its own separate Telegram alert with title, ML category, date, official document URL, and portal source page.
- **Single Persistent Status Message:** When `SEND_STATUS_MESSAGES=true`, the bot creates **one** status message and edits it in place after each monitoring cycle using Telegram's `editMessageText` API instead of sending a new status message every 5 minutes.
  - The message ID is stored in the SQLite `bot_state` table under the key `status_message_id`.
  - After application restarts, the bot reads `status_message_id` from SQLite and continues editing the same status message.
  - On transient edit failures, the bot keeps the stored ID and does **not** send a duplicate message; it only creates a replacement if Telegram reports the old message no longer exists or cannot be edited.
  - Example status text when no new notices are found:
    ```text
    ✅ SSC Website Check Complete
    No new SSC notifications found in this check.
    The next check is scheduled in approximately 5 minutes.
    🕒 Last checked: 2026-12-26 11:00:00
    ```
  - Example status text when a website check fails or returns incomplete results:
    ```text
    ⚠️ SSC Website Check Failed
    I could not verify the SSC website successfully. I will retry after the configured interval.
    🕒 Last checked: 2026-12-26 11:00:00
    ```
- To customize the check interval on the fly (e.g. every 10 minutes):
  ```powershell
  python main.py --interval 600
  ```

### 2. Single Check Cycle
Runs one check cycle, notifies you of new notices or sends a completion status message, and terminates:
```powershell
python main.py --once
```

### 3. Safe Test Mode (Dry Run)
Runs the complete scraper, database check, and ML categorization **without sending real Telegram messages or modifying the database**:
```powershell
python main.py --test-mode
```

---

## 🛑 How to Stop the Bot Safely

When running continuous monitoring locally, **press `Ctrl + C`** in your PowerShell terminal. On Linux/Docker hosts (such as Render), sending `SIGTERM` triggers the same graceful shutdown.

The bot catches both `SIGINT` and `SIGTERM`, finishes any active database write or notification step safely, releases `LOCK_FILE`, logs a clean exit message, and exits without sleeping for the rest of the interval:
```text
[Shutdown] Received signal SIGTERM. Finishing any active step and shutting down cleanly...
[Shutdown] Bot stopped cleanly. Goodbye!
```
> [!CAUTION]
> Avoid closing the terminal window with the red X while an operation is running. Using `Ctrl + C` guarantees all SQLite database connections are committed and closed cleanly.

---

## 🧪 Testing & Diagnostics

Automated tests and manual live diagnostics are kept strictly separate so normal `pytest` runs are fast, offline, and never contact `ssc.gov.in` or send real Telegram messages.

### Automated Tests (Offline & Safe with `pytest`)
Run the entire automated test suite (`test_automated.py`, `test_classifier.py`, `test_database.py`, and `test_integration.py`):

```powershell
python -m pytest -v
```

You can also run an individual test file:
```powershell
python -m pytest test_automated.py -v
python -m pytest test_classifier.py -v
python -m pytest test_database.py -v
python -m pytest test_integration.py -v
```

### Manual Live Diagnostics (Contacts Real Services)
Run these manually only when you want to verify your live internet connection, `ssc.gov.in` scraping, or Telegram delivery:

```powershell
# 1. Test live scraping against https://ssc.gov.in/ (opens headless Chromium)
python check_scraper.py

# 2. Send a real test message to your Telegram chat (requires .env)
python check_telegram.py
```

---

## 💻 Local Execution vs. Always-On Cloud Hosting

### Running Locally (On Your PC)
- **How it works:** You run `python main.py` in your terminal.
- **Important Requirement:** Your computer must remain **turned on, awake, and connected to the internet**. If your laptop goes to sleep, hibernates, or loses Wi-Fi, the bot cannot scrape the website or send alerts until you wake it up.

### Deploying to Render (Background Worker with Docker)
To run 24/7 on Render without keeping your personal computer on:
1. **Service type:** **Background Worker**
2. **Runtime:** **Docker** *(uses the repository's `Dockerfile`, based on `mcr.microsoft.com/playwright/python:v1.66.0-noble`, which matches `playwright==1.66.0` in `requirements.txt`)*
3. **Start command:** `python -u main.py`
4. **Instance count:** Use **exactly 1 worker instance** (do not enable autoscaling; `bot.lock` only prevents duplicate processes inside a single container).
5. **Persistent Disk:** Attach a persistent disk mounted at **`/var/data`**.
6. **Environment variables** *(set in the Render Dashboard — never commit `.env`)*:
   - Required secrets: `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`
   - Persistent paths & monitoring settings:
     - `DATABASE_PATH=/var/data/notices.db`
     - `MODEL_PATH=/var/data/ssc_classifier.joblib`
     - `LOCK_FILE=/var/data/bot.lock`
     - `LOG_FILE=/var/data/bot.log`
     - `CHECK_INTERVAL_SECONDS=300`
     - `SEND_STATUS_MESSAGES=true`
7. **Costs & Limits:** Render Background Workers and Persistent Disks are paid features (not available on the free tier). This repository does not create or deploy any cloud infrastructure automatically.

### One-Time SQLite Database Migration (`/var/data/notices.db`)
Before starting the Render worker for the first time, migrate your existing local `notices.db` so all previously sent notice records and deduplication history are preserved:
1. **Stop any running local instance** of the bot so SQLite finishes all writes cleanly.
2. **Create a backup copy** of your local `notices.db` and keep that original local backup safe.
3. **Copy your backed-up `notices.db` to `/var/data/notices.db`** on the Render persistent disk (for example via Render Shell / `scp`).
4. **Do not replace `notices.db` with an empty database** — an empty database loses all prior notice history and `bot_state` (`status_message_id`). On first startup with the migrated database, the bot automatically creates the `bot_state` table if it is not yet present without altering any existing `notices` rows.

### Other Always-On Hosting Options (VPS / Cloud)
1. **Linux Virtual Private Server (VPS):** A lightweight cloud server (e.g., Ubuntu on DigitalOcean, Hetzner, or AWS Lightsail) can run the bot 24/7 inside a `systemd` service or Docker container.
2. **Costs & Limits:** Cloud servers are generally **not completely free**. A basic VPS costs around \$4–\$6/month. "Free-tier" cloud platforms often put inactive processes to sleep after 15 minutes or restrict background Chromium browsers.
3. **No Automatic Deployment:** This project does not deploy or create any cloud infrastructure automatically. Do not sign up for hosting or incur costs without evaluating your own needs.

---

## ⏱️ Realistic Notification Timing (Latency & Expectations)

Notifications are **automated**, but **not instantaneous**:
- **Polling Interval:** If the bot checks every 5 minutes (300s), a notice published right after a check will be detected on the next cycle (up to 5 minutes later).
- **Website CDN Caching:** Government servers frequently use caching layers; a new notice may take a few minutes to populate across all public edge nodes.
- **Scraper Execution:** Headless Chromium takes ~5–8 seconds to render JavaScript and parse DOM elements.
- **Telegram Delivery:** Delivered via HTTPS POST to Telegram's cloud within 1–2 seconds.
- **Summary:** Expect alerts to reach your Telegram within **0 to 5 minutes** of becoming visible on `https://ssc.gov.in/`.

---

## 🔧 Troubleshooting Guide

| Problem | Root Cause | Solution |
| :--- | :--- | :--- |
| **`401 Unauthorized` on Telegram** | Typo or revoked bot token | Check `TELEGRAM_BOT_TOKEN` in `.env`. Copy fresh token from `@BotFather`. |
| **`400 Bad Request: chat not found`** | Incorrect chat ID or missing `/start` | Open your bot in Telegram and click **Start** or send `/start`. Verify ID with `@userinfobot`. |
| **Playwright Timeout Error** | SSC website slow or Chromium missing | Verify internet connection. Run `playwright install chromium`. |
| **Scraper returns 0 notices** | Temporary server outage or layout change | The bot automatically preserves database records and retries next cycle. Check `bot.log`. |
| **Model file missing** | `ssc_classifier.joblib` deleted | Run `python train_model.py`. The bot also includes an automatic rule-based fallback so it never crashes. |
| **SQLite database locked** | Another Python process is using `notices.db` | Close any other running instances of `main.py` in Task Manager. |

---

## 🔒 Security Best Practices
- Never commit `.env` or your real Telegram Bot tokens to source control.
- Your `.gitignore` is already pre-configured to keep credentials, virtual environment, log files, and database files safe.
