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
- ORM & DB: Flask-SQLAlchemy with SQLite (dev) → PostgreSQL (prod)
- Templates: Jinja2 (Flask templates)
- Authentication: Werkzeug password hashing; session-based auth (Flask-Login optional)
- AI/Recommendation: Deterministic rule/scoring engine 
- Hosting: Render
- Email: Kit

## Required Skills
- Python web development (Flask, SQLAlchemy)
- Frontend templating (HTML, Jinja2) for form and results pages
- Data curation (cleaning and tagging strain data: feelings, THC, subspecies, tags)
- Basic product/UX design for form and recommendation presentation


## High-level Architecture
1. Client (browser) — user fills registration/recommendation form
2. Flask API — validates input, creates user record, invokes recommender
3. Database — stores users, profile preferences, likes, and strain metadata
4. Recommender — scores and returns top N strains (rule-based for MVP)
5. Store layer — Button from strain/on page → store URL(s); click tracking via redirect endpoint
6. Analytics — logs recommendations and outbound clicks

## Data algorithm (minimal)
- User: id, name, email, location, password_hash, desired_feeling, created_at
- UserProfile: one-to-one with User; stores the profile photo filename
- ProfileFavoriteFeeling: profile-to-feeling preferences
- ProfileLikedStrain: profile-to-strain likes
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

The scored strain catalog is stored in [`data/strain_scores.json`](../data/strain_scores.json). Each strain has an ID, name, subspecies, and score for every supported feeling. The current JSON was exported from the existing local database; its provenance metadata records that it originated from the former Kushy dataset import. Replace those records with reviewed in-house data before treating the catalog as in-house content. The JSON catalog is read-only at runtime and shipped in the container image.

Profile likes are stored as strain IDs in the `User_Profile.liked_strains` JSON column. For an existing database, back it up and run `python -m flask --app Main migrate-strain-json` once against the same database used by the app. This copies existing likes into profile JSON and removes the legacy strain tables.

Each strain receives one score per feeling: euphoric, relaxed, creative, energetic, focused, and aroused. Scores are heuristic mappings of the dataset's effect labels, not measured outcomes: a direct label match scores 10, a configured synonym scores 8, and an unmatched or missing effect scores 1. The synonym mappings are maintained in `Main.py`. The dataset and scoring version are recorded in the database so the import runs once per version.

## Minimal Run Checklist
1. Create a virtualenv and install dependencies from `requirements.txt`.
2. Verify that `data/strain_scores.json` contains the production strain catalog and a score for every supported feeling.
3. Start app: `python Main.py` and test registration, recommendations, and profiles.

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
