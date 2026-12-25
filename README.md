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
| `SEND_STATUS_MESSAGES` | `true` | Send periodic "✅ Check Complete" and "⚠️ Check Failed" status messages to Telegram. |
| `DATABASE_PATH` | `notices.db` | Local SQLite database file path. |
| `MODEL_PATH` | `ssc_classifier.joblib` | Saved machine learning pipeline file. |
| `MAX_SCRAPER_RETRIES` | `2` | Number of retries if website times out. |
| `REQUEST_TIMEOUT_SECONDS` | `45` | HTTP request timeout for Playwright and Telegram. |
| `MAX_PAGES_TO_SCRAPE` | `1` | Number of Notice Board pages to inspect. |
| `LOG_LEVEL` | `INFO` | Console & file logging verbosity (`DEBUG`, `INFO`, `WARNING`). |
| `LOG_FILE` | `bot.log` | Path for persistent execution logs. |

---

## 🏃 Running Modes

### 1. Continuous 5-Minute Monitoring (The Main Bot)
The primary mode that monitors `https://ssc.gov.in/` continuously every 5 minutes:
```powershell
python main.py
```
- **Sequential Non-Overlapping Cycles:** Each check logs its start time and completion time. The 5-minute timer starts *after* the previous check completes, ensuring checks never overlap.
- **Single Process Guarantee:** Uses native file locking (`bot.lock`) to prevent multiple conflicting monitor processes from running simultaneously.
- **Immediate Alerts for New Notices:** Delivers title, ML category, date, official document URL, and portal source page.
- **Periodic Status Messages:** If no new notices appear in a check cycle, sends:
  ```text
  ✅ SSC Website Check Complete
  No new SSC notifications found in this check.
  The next check is scheduled in approximately 5 minutes.
  ```
- **Failure Notification & Safe Retry:** If the website cannot be verified or times out, sends:
  ```text
  ⚠️ SSC Website Check Failed
  I could not verify the SSC website successfully. I will retry after the configured interval.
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

When running continuous monitoring, **press `Ctrl + C`** in your PowerShell terminal.

The bot intercepts the interrupt signal, finishes any ongoing database write safely, logs a clean exit message, and shuts down:
```text
2026-10-23 17:35:00 [INFO] [Shutdown] Received interrupt signal (Ctrl+C). Bot stopped cleanly. Goodbye!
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

### Deploying to an Always-On Host (VPS / Cloud)
If you want 24/7 monitoring without leaving your personal laptop running:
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
