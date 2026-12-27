# MVP: AI-powered Cannabis Strain Recommender

## Vision
An AI-powered web app that collects basic user details (name, location, email, desired feeling) and returns a short, personalized list of cannabis strain recommendations with links to online stores where the strain can be purchased.

## Goals for the MVP
- Collect user profile and desired feeling via a simple form
- Return 6 personalized strain suggestions per user
- Provide purchase links for recommended strains
- Track clicks (redirects) for basic conversion metrics

## Stack (recommended for MVP)
- Backend: Python 3.10+, Flask
- Database: MongoDB via PyMongo (`User-Data` and `Strain-Data` collections)
- Templates: Jinja2 (Flask templates)
- Authentication: Werkzeug password hashing; session-based auth (Flask-Login optional)
- AI/Recommendation: Deterministic rule/scoring engine 
- Hosting: Render
- Email: Kit

## Required Skills
- Python web development (Flask, PyMongo)
- Frontend templating (HTML, Jinja2) for form and results pages
- Data curation (cleaning and tagging strain data: feelings, THC, subspecies, tags)
- Basic product/UX design for form and recommendation presentation


## High-level Architecture
1. Client (browser) — user fills registration/recommendation form
2. Flask API — validates input, creates user record, invokes recommender
3. MongoDB — stores users, embedded profile preferences/likes, and strain metadata
4. Recommender — scores and returns top N strains (rule-based for MVP)
5. Store layer — Button from strain/on page → store URL(s); click tracking via redirect endpoint
6. Analytics — logs recommendations and outbound clicks

## Data algorithm (minimal)
- User: id, name, email, location, password_hash, desired_feeling, created_at
- User profile: favorite feelings and liked strain IDs embedded in each user document
- Strain: id, name, subspecies (indica/sativa/hybrid), thc_percent, tags (array), feelings (array)
- ClickEvent: id, user_id, strain_id, store, timestamp

## Recommendation Strategy (MVP)
1. Filter strains by `desired_feeling` tag
2. Score matches by:
   - Exact feeling match (primary)
   - Subspecies boost (optional if user preference exists)
   - THC range proximity when applicable
3. Return top 6 results with short descriptions and store links

## Data Flow (step-by-step)
1. User submits form (POST `/register`)
2. Server validates and hashes the password; creates user row
3. Server queries `Strain` table where `feelings` contains user `desired_feeling`
4. Apply simple scoring and select top results
5. Render `Home` template with `name`, `desired_feeling`, and `recommendations`
6. User clicks a store link → hit `/outbound?user=...&strain=...&store=...` redirect handler that logs the ClickEvent then forwards to retailer URL

## Strain dataset and feeling scores

The scored strain catalog is stored in MongoDB's `Strain-Data` collection at runtime. Each record has an ID, name, subspecies, and score for every supported feeling. The starting catalog is [`data/strain_scores.json`](../data/strain_scores.json). The current JSON was exported from the existing local database; its provenance metadata records that it originated from the former Kushy dataset import. Replace those records with reviewed in-house data before treating the catalog as in-house content.

Set `MONGO_URI` and `SECRET_KEY` in the environment or `.env` file. To import the existing SQL user/profile data and seed strain records, also set `DATABASE_URL` to the legacy database and run:

```sh
flask --app Main migrate-to-mongodb
```

The import is safe to rerun: existing MongoDB users and strains are left unchanged, and the SQL source is not modified. Runtime reads and writes use MongoDB; `DATABASE_URL` is only needed for this import. User profile preferences and liked strain IDs are embedded in each `User-Data` document. Profile-photo storage and upload controls have been removed.

Each strain receives one score per feeling: euphoric, relaxed, creative, energetic, focused, and aroused. Scores are heuristic mappings of the dataset's effect labels, not measured outcomes: a direct label match scores 10, a configured synonym scores 8, and an unmatched or missing effect scores 1. The synonym mappings are maintained in `Main.py`. The dataset and scoring version are recorded in the database so the import runs once per version.

## Render deployment

The root `render.yaml` configures Render's native Python runtime, using `requirements.txt` for the build and Gunicorn to serve `Main:app`. Render generates `SECRET_KEY`; provide `MONGO_URI` in the Render Dashboard. The `.python-version` file selects Python 3.12.

For a new MongoDB database without legacy SQL data, run `flask --app Main seed-strains` once from an environment that can connect to MongoDB. This inserts the local catalog into `Strain-Data` and leaves existing strain records unchanged. New registrations and liked strains are stored in the `User-Data` collection.

## Minimal Run Checklist
1. Create a virtualenv and install dependencies from `requirements.txt`.
2. Set `MONGO_URI` and `SECRET_KEY`.
3. For a new database, run `flask --app Main seed-strains`. To import the existing SQL user/profile data as well, set `DATABASE_URL` and run `flask --app Main migrate-to-mongodb`.
4. Start locally with `python Main.py`, or deploy on Render from the root `render.yaml`.

## Security & Compliance Notes
- Hash passwords with `werkzeug.security.generate_password_hash`
- Do not log plaintext emails or passwords


## Next Steps (implementation order)
1. Fix DB models in `Main.py` and align form field names
2. Seed + strain data + THC_level data for all target feelings
3. Add Recommender tracking [logs, outbound clicks, likes]
4. Add password hashing and simple session/auth
5. Add unit tests for recommender logic

---
