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
3. Database — stores users and strain metadata
4. Recommender — scores and returns top N strains (rule-based for MVP)
5. Store layer — Button from strain/on page → store URL(s); click tracking via redirect endpoint
6. Analytics — logs recommendations and outbound clicks

## Data algorithm (minimal)
- User: id, name, email, location, password_hash, desired_feeling, created_at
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

## Minimal Run Checklist
1. Create virtualenv and install deps (add `requirements.txt`): `Flask`, `Flask-SQLAlchemy`, `Werkzeug`
2. Run `populate_strains.py` to seed the `Strain` table
3. Start app: `python Main.py` and test form → results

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


