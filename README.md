# Folio: AI-powered job application tracker

[![Tests](https://github.com/MajorFrieza/ai-powered-job-application-tracker/actions/workflows/tests.yml/badge.svg)](https://github.com/MajorFrieza/ai-powered-job-application-tracker/actions/workflows/tests.yml)

**Live demo:** <https://ai-powered-job-application-tracker-ggdf.onrender.com>. Click "Try the demo" to explore with fictional sample data, no sign-up needed. It runs on a free tier, so the first visit can take up to a minute while the server starts.

![A 30-second tour: the home page, the demo overview, dragging a card on the board, filling in a new application from pasted job text, an AI CV match, and switching to light mode](docs/demo.gif)

A portfolio project for organizing a job search: track applications on a board, fill them in from a job link, and let AI check each job against your CV.

## Features

- Sign up, log in, and log out with Django authentication.
- Add, edit, list, and delete job applications.
- Track applications in Applied, Interview, Offer, and Rejected statuses.
- Record application deadlines. When a deadline has passed, the application's card, list row, and overview row are tinted and labelled "Deadline passed" (not for rejected applications).
- Move cards between statuses on the kanban board by dragging, or with the card's "Move to" menu (keyboard and touch friendly).
- Keep a status history for each application, shown as a timeline on its edit page.
- Search, filter, and sort in both the list and the board: filter by status, deadline passed, or deadline within 7 days, and sort by date applied or by deadline (soonest first). The chosen sort order is remembered.
- Autofill a new application from a job link, or from pasted job text when a site cannot be read. Details come from the job data the page publishes when available; otherwise the AI model locates them and every value is checked against the page text before it is used. The description is copied from the posting, never written by the model, and nothing is saved until the user reviews the form.
- Record location and job type for each application.
- Show the company's logo on its card from an optional company website (such as `dhl.com`). The server finds the icon the company's own site publishes, falling back to DuckDuckGo's and Google's icon services, and keeps the company's initial when no real logo exists. Only websites saved on the user's own applications are looked up, results are cached for a week, and SVG images are never served.
- Analyze a job description for a short summary, required skills, skills to highlight, and things to note. The summary is limited to about a quarter of the description's length, and each saved analysis records the model that produced it and when.
- View an overview with counts by status and progress numbers: response rate, share that reached interview, average days to first reply, and applications in the last 30 days.
- Add a CV by dragging in a PDF or Word file (its text is read for the user to check; the file is not stored) or by pasting the text.
- Compare a saved CV with any job description: a short fit summary, the requirements the CV shows (each backed by a quote from the CV, checked by the server), and the requirements it does not show.
- Export all applications as a CSV file.
- Switch between dark and light mode. The choice is remembered in the browser.
- Try the app without signing up: an optional shared demo account with fictional sample data, reset on every start.
- Keep each user's application data scoped to their account.

## Screenshots

Taken from the demo account, which contains fictional sample data.

**Home page.** What visitors see before logging in, with a one-click demo.

![Home page with a flowing green ribbon behind the headline, a Try the demo button, a screenshot of the board, and four feature sections](docs/screenshots/landing.png)

**Log in.** Just the form, with a button to show the password. Sign up looks the same.

![Log in page with a centred form for username and password](docs/screenshots/login.png)

**Overview.** Counts by status, progress numbers, and the latest applications. An application whose deadline has passed is shown in red.

![Overview page with status counts and latest applications](docs/screenshots/dashboard.png)

**Board.** Drag a card to another column to change its status.

![Kanban board with applications in four status columns](docs/screenshots/board.png)

**Light mode.** The sun and moon button in the sidebar switches between dark and light.

![The same board in light mode](docs/screenshots/board-light.png)

**List.** The same applications as a table, with search, a status filter, and inline status changes.

![Application list with deadlines and status selectors](docs/screenshots/list.png)

**Autofill.** Paste a job link, or the job text, to fill in the new application.

![New application dialog with the autofill box](docs/screenshots/add-dialog.png)

**AI analysis.** A short summary, required skills, skills to highlight, and things to note, labelled with the model that wrote it.

![Job description analysis with summary, skills, and things to note](docs/screenshots/analysis.png)

**CV match.** Every requirement the CV is said to meet comes with a quote from the CV, which the server checks before showing it.

![CV match with fit summary, quoted evidence, and missing requirements](docs/screenshots/cv-match.png)

## Technology stack

- **Backend:** Python 3.12+ and Django 5.2
- **REST API:** Django REST Framework
- **Application data:** MongoDB via PyMongo
- **Authentication and sessions:** Django auth backed by SQLite
- **Frontend:** Django templates, Bootstrap 5, HTML, CSS, and vanilla JavaScript `fetch`
- **AI:** Gemini API via Google's GenAI Python SDK, called from the Django server
- **Deployment preparation:** Render, Gunicorn, and WhiteNoise

## Local setup

### Requirements

- Python 3.12 or later
- A MongoDB instance (MongoDB Atlas is suitable)
- A Gemini API key for live AI analysis (optional for the rest of the app)

### First-time setup

Open PowerShell in the project folder (the folder containing `manage.py`). If you have not created the virtual environment yet:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

Create a local `.env` from the example only if you do not already have one:

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
notepad .env
```

If `.env` already exists, open it with `notepad .env` and edit it there. **Do not copy `.env.example` over an existing `.env`**. That can overwrite your local settings. The real `.env` is ignored by Git and must never be committed, pasted into chat, or shown in a screenshot.

Generate a Django secret key:

```powershell
python -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"
```

Put the generated value in `DJANGO_SECRET_KEY` in `.env`. Configure `MONGODB_URI` with the URI from your Atlas cluster's **Connect → Drivers** screen and set `MONGODB_DATABASE=job_tracker`. The URI must use a MongoDB **database user** created for the cluster, not your Atlas website login. Make sure your development IP is allowed in Atlas Network Access. URL-encode special characters in the database user's password if needed.

`GEMINI_API_KEY` is only needed for live job-description analysis. Create a key in Google AI Studio and put it in the private `.env` file. You can leave its placeholder while setting up the tracker; AI analysis will not work until you add a valid key. The key is used only on the server and must never be placed in browser JavaScript. Review the current [Gemini API pricing and free-tier details](https://ai.google.dev/gemini-api/docs/pricing); availability, limits, and data terms vary by model and account.
Dates such as "today" and passed deadlines follow `DJANGO_TIME_ZONE` (`Asia/Kuala_Lumpur` by default; any name from the IANA time zone list works). Stored timestamps stay in UTC.

Set `GEMINI_MODEL=gemini-3.8-flash` in `.env` to use the current model available to new Gemini API users.

#### When the AI model is busy

Popular models are sometimes overloaded. Each AI request has a time limit (`AI_TIMEOUT_SECONDS`, 15 by default) and tries two Gemini models on the same API key, once each:

1. `GEMINI_MODEL`, the main model.
2. `GEMINI_FALLBACK_MODEL`, a lighter model (`gemini-3.5-flash-lite` by default), used when the main model is busy or fails. Set it empty to turn it off.

Every saved analysis records which model produced it.

After changing `requirements.txt`, update the packages in your virtual environment:

```powershell
python -m pip install -r requirements.txt
```

### Run the app later

Whenever you want to start the app again, open PowerShell in the project folder. The virtual environment only needs to be activated in each new terminal session:

```powershell
.\.venv\Scripts\Activate.ps1
python manage.py runserver
```

Open <http://127.0.0.1:8000/> in your browser. To stop the server, press **Ctrl+C** in PowerShell. Closing the terminal also stops the local server; repeat the commands above the next time you want to use the app. Your MongoDB application records remain in Atlas.

If PowerShell blocks activation because of its execution policy, you can activate it for just the current PowerShell process, then start the server:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy RemoteSigned
.\.venv\Scripts\Activate.ps1
python manage.py runserver
```

Run these setup checks after installing dependencies or changing project configuration:

```powershell
python manage.py migrate
python manage.py check
```

Create an account at `/accounts/signup/`, add applications at `/applications/`, view the board at `/board/`, and see the dashboard at `/`.

### Demo account (optional)

Set `DJANGO_DEMO_MODE=True` in `.env`, then create the demo account and its sample applications:

```powershell
python manage.py seed_demo
```

The landing and login pages then show a "Try the demo" button that logs in to a shared account named `demo`. Run `seed_demo` again at any time to reset its data. The username `demo` cannot be registered, the account has no password, and a banner warns visitors that the data is shared. Each user, including the demo account, can run at most 30 analyses and 30 autofills an hour.

### Test

```powershell
python manage.py test applications accounts
Get-ChildItem static\applications\*.js | ForEach-Object { node --check $_.FullName }
```

The automated tests mock MongoDB and the AI provider; they do not require credentials or make API calls. GitHub Actions runs the same checks on every push and pull request (`.github/workflows/tests.yml`). For a complete demo, configure MongoDB and (if you want to show AI analysis) a Gemini API key, then verify those services locally.

## API endpoints

All application API endpoints require the user to be authenticated.

| Method | Endpoint | Purpose |
| --- | --- | --- |
| `GET` / `POST` | `/api/applications/` | List or create applications |
| `GET` / `PUT` / `DELETE` | `/api/applications/{id}/` | Retrieve, replace, or delete one application |
| `PATCH` | `/api/applications/{id}/status/` | Update an application's status |
| `POST` | `/api/applications/{id}/analyze/` | Analyze and save a job description |
| `POST` | `/api/applications/{id}/cv-match/` | Compare the user's saved CV with the job description and save the result (20 per hour) |
| `POST` | `/api/applications/autofill/` | Read a job link or pasted text and return form values (saves nothing; limited to 30 requests per hour) |

## Technical decisions

- **PyMongo for application documents:** The project stores job applications in MongoDB without adding an ORM abstraction. Django's built-in ORM remains responsible for users, sessions, and authentication in SQLite.
- **Owner key on every application:** Each MongoDB document stores its owner's key, and every read and write filters by it, so clients cannot select another user's records by changing an ID in a request. The key is a random value stored with the user (`accounts.AccountProfile`), not the user's numeric ID: if the SQLite user database is recreated, numeric IDs start again from 1, and a new user would otherwise see an earlier user's records. Users that existed before this change keep their numeric ID as their key, so their records stay linked.
- **DRF serializers and Django forms:** Both API and template submissions are validated on the server. Browser validation improves usability but is not trusted as a security boundary.
- **AI calls stay on the server:** The browser sends a job description to Django; Django reads the secret API key from the environment, makes one provider request, validates the structured response, and saves the result to MongoDB.
- **Vanilla JavaScript for the board:** The board uses `fetch` with a CSRF token to request JSON and patch only the status field. No client-side framework or full-page reload is required.
- **Autofill fetches pages safely:** Fetching a user-supplied URL from the server can be abused to reach internal services. The fetcher allows only http and https on ports 80 and 443, refuses hosts that resolve to any private, loopback, or link-local address, connects to the exact address it checked (so DNS cannot change between the check and the request), re-checks every redirect, and limits time and response size. Sites such as LinkedIn and Indeed usually block automated reading; the app then asks the user to paste the job text.
- **CV comparisons cannot invent experience:** The model must quote the CV line that supports each requirement it says the CV meets, and the server keeps only quotes that appear in the CV. The CV is stored per user in MongoDB, sent to the AI provider only when the user asks for a comparison, and deleting it also deletes every comparison made from it. The shared demo account uses a fixed, fictional CV that visitors cannot change.
- **Status history:** Each status change is appended to the application's `status_history` with its time. An application saved directly in a later status records when it was logged, not when the employer replied, so only real changes count towards "days to first reply".
- **Tests never touch real data:** The test run ignores `MONGODB_URI`, so a missing mock fails instead of reading or writing the real database.
- **SQLite for Django auth:** This keeps Django's user and session features on its supported ORM path. For hosted demos, SQLite persistence depends on the hosting filesystem; on ephemeral instances, users can be lost after a restart or redeploy. Use a persistent disk or a managed relational database if durable hosted accounts are required.

## Deployment preparation: Render

`render.yaml` describes a Render web service. To deploy:

1. Push this repository to GitHub and create MongoDB Atlas and Google AI Studio credentials if using AI analysis.
2. In Render, create a Blueprint from the repository and select the service in `render.yaml`.
3. In the service's environment settings, set:
   - `DJANGO_ALLOWED_HOSTS` to the Render hostname, such as `your-service.onrender.com`.
   - `DJANGO_CSRF_TRUSTED_ORIGINS` to the full HTTPS origin, such as `https://your-service.onrender.com`.
   - `MONGODB_URI` and `GEMINI_API_KEY` to their private values.
4. In MongoDB Atlas, allow connections from Render. Render's free tier has no fixed outgoing IP address, so this usually means adding `0.0.0.0/0` under **Network Access**; the database user's password is then the only protection, so keep it long and private.
5. Deploy and check the Render logs and the service URL. On every start, `seed_demo` recreates the demo account (`DJANGO_DEMO_MODE` is on in `render.yaml`).

The Blueprint generates `DJANGO_SECRET_KEY`. Never commit real keys or URIs to this repository. On Render's free tier the SQLite user database is recreated on every deploy and restart, so accounts other than the demo account are lost; their MongoDB records remain but are no longer linked to any user, and new users never see them. To keep accounts, create a hosted Postgres database (for example a free one from Neon) and set `DATABASE_URL` to its connection string in Render. Accounts and sessions then live in Postgres, and `migrate` creates its tables during the build. Without `DATABASE_URL`, SQLite is used.
