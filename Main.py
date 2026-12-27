import hmac
import json
import os
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from pathlib import Path

import click
from bson import ObjectId
from bson.errors import InvalidId
from dotenv import load_dotenv
from flask import (
    Flask,
    abort,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from flask_login import (
    LoginManager,
    UserMixin,
    current_user,
    login_required,
    login_user,
    logout_user,
)
from pymongo import MongoClient
from pymongo.errors import DuplicateKeyError
from sqlalchemy import MetaData, Table, create_engine, inspect, select
from werkzeug.security import check_password_hash, generate_password_hash




load_dotenv(Path(__file__).resolve().with_name(".env"))

app = Flask(__name__)
secret_key = os.getenv("SECRET_KEY")
if not secret_key:
    raise RuntimeError("SECRET_KEY must be set in the environment or .env file")

mongo_uri = os.getenv("MONGO_URI")
if not mongo_uri:
    raise RuntimeError("MONGO_URI must be set in the environment or .env file")

cluster = MongoClient(mongo_uri, serverSelectionTimeoutMS=5000)
mongo_db = cluster["User-Data"]
user_collection = mongo_db["User-Data"]
strain_collection = mongo_db["Strain-Data"]


app.config.update(SECRET_KEY=secret_key)

login_manager = LoginManager()
login_manager.login_view = "login"
login_manager.init_app(app)


class UserProfile:
    def __init__(self, data=None):
        data = data or {}
        self.favorite_feelings = list(data.get("favorite_feelings") or [])
        self.liked_strains = list(data.get("liked_strains") or [])


class User(UserMixin):
    def __init__(self, document):
        self.document = document
        self.id = document["_id"]
        self.name = document.get("name")
        self.email = document.get("email")
        self.password = document.get("password")
        self.date_added = document.get("date_added")
        self.desired_feeling = document.get("desired_feeling")
        self.profile = UserProfile(document.get("profile"))

    def get_id(self):
        return str(self.id)


@lru_cache(maxsize=1)
def ensure_user_indexes():
    user_collection.create_index("email", unique=True)


FEELING_ORDER = (
    "euphoric",
    "relaxed",
    "creative",
    "energetic",
    "focused",
    "aroused",
)
DESIRED_FEELINGS = set(FEELING_ORDER)

STRAIN_CATALOG_PATH = Path(__file__).resolve().parent / "data" / "strain_scores.json"
STRAIN_CATALOG_SCHEMA_VERSION = 1
VALID_SUBSPECIES = {"Hybrid", "Indica", "Sativa"}


@dataclass(frozen=True)
class ScoredStrain:
    id: str
    name: str
    subspecies: str | None
    scores: dict[str, int]

    @property
    def strain_name(self):
        return self.name


def validate_strain_records(records):
    strains = {}
    for record in records:
        if not isinstance(record, dict):
            raise RuntimeError("Invalid strain record")
        strain_id = record.get("id") or record.get("_id")
        if not isinstance(strain_id, str):
            raise RuntimeError("Invalid strain record")
        if record.get("id", strain_id) != strain_id:
            raise RuntimeError(f"Invalid strain record: {strain_id}")
        name = record.get("name")
        subspecies = record.get("subspecies")
        scores = record.get("scores")
        if not isinstance(name, str) or not name:
            raise RuntimeError(f"Invalid strain name: {strain_id}")
        if subspecies is not None and subspecies not in VALID_SUBSPECIES:
            raise RuntimeError(f"Invalid subspecies for strain: {strain_id}")
        if not isinstance(scores, dict) or set(scores) != DESIRED_FEELINGS:
            raise RuntimeError(f"Invalid feeling scores for strain: {strain_id}")
        if any(
            not isinstance(score, int) or not 0 <= score <= 10
            for score in scores.values()
        ):
            raise RuntimeError(f"Invalid score value for strain: {strain_id}")
        strains[strain_id] = ScoredStrain(
            id=strain_id,
            name=name,
            subspecies=subspecies,
            scores=scores,
        )
    return strains


def read_strain_catalog_file():
    catalog = json.loads(STRAIN_CATALOG_PATH.read_text(encoding="utf-8"))
    if catalog.get("schema_version") != STRAIN_CATALOG_SCHEMA_VERSION:
        raise RuntimeError("Unsupported strain catalog schema version")
    if catalog.get("feelings") != list(FEELING_ORDER):
        raise RuntimeError("Strain catalog feelings do not match the application")
    strains = catalog.get("strains", {})
    records = []
    for strain_id, record in strains.items():
        if not isinstance(record, dict) or record.get("id") != strain_id:
            raise RuntimeError(f"Invalid strain record: {strain_id}")
        records.append(record)
    validate_strain_records(records)
    return records


@lru_cache(maxsize=1)
def load_strain_catalog():
    records = list(strain_collection.find({}))
    if not records:
        raise RuntimeError(
            "The Strain-Data collection is empty; run `flask --app Main "
            "seed-strains` to import the strain catalog."
        )
    return validate_strain_records(records)


def seed_strain_catalog():
    inserted_strains = 0
    for record in read_strain_catalog_file():
        result = strain_collection.update_one(
            {"_id": record["id"]},
            {"$setOnInsert": record},
            upsert=True,
        )
        if result.upserted_id is not None:
            inserted_strains += 1
    load_strain_catalog.cache_clear()
    return inserted_strains


def get_strain_by_id(strain_id):
    return load_strain_catalog().get(strain_id)


def get_profile_liked_strains(profile):
    catalog = load_strain_catalog()
    return [
        catalog[strain_id]
        for strain_id in sorted(profile.liked_strains or [], key=str.casefold)
        if strain_id in catalog
    ]


def read_legacy_table(connection, inspector, table_name):
    if table_name not in inspector.get_table_names():
        return []
    table = Table(table_name, MetaData(), autoload_with=connection)
    return [dict(row) for row in connection.execute(select(table)).mappings()]


def parse_string_list(value):
    if isinstance(value, str):
        value = json.loads(value)
    if value is None:
        return []
    if not isinstance(value, (list, tuple, set)):
        raise RuntimeError("Expected a list in legacy profile data")
    if any(not isinstance(item, str) for item in value):
        raise RuntimeError("Legacy profile lists must contain strings")
    return list(value)


@app.cli.command("migrate-to-mongodb")
def migrate_to_mongodb_command():
    """Import SQL user data and the strain catalog into MongoDB."""
    database_url = os.getenv("DATABASE_URL")
    if not database_url:
        raise click.ClickException(
            "DATABASE_URL must point to the legacy SQL database for this import."
        )

    ensure_user_indexes()
    source_engine = create_engine(database_url)
    imported_users = 0
    existing_users = 0
    imported_strains = 0
    try:
        inspector = inspect(source_engine)
        with source_engine.connect() as connection:
            legacy_users = read_legacy_table(connection, inspector, "User-Data")
            if not legacy_users:
                if "User-Data" not in inspector.get_table_names():
                    raise click.ClickException(
                        "The legacy database does not contain a User-Data table."
                    )

            legacy_profiles = read_legacy_table(
                connection, inspector, "User_Profile"
            )
            profile_by_user = {
                profile["user_id"]: profile for profile in legacy_profiles
            }
            profile_id_to_user_id = {
                profile["id"]: profile["user_id"]
                for profile in legacy_profiles
                if profile.get("id") is not None
            }

            for favorite in read_legacy_table(
                connection, inspector, "Profile_Favorite_Feeling"
            ):
                user_id = profile_id_to_user_id.get(favorite.get("profile_id"))
                if user_id in profile_by_user:
                    profile = profile_by_user[user_id]
                    profile.setdefault("favorite_feelings", []).append(
                        favorite["feeling"]
                    )

            legacy_likes = read_legacy_table(
                connection, inspector, "Profile_Liked_Strain"
            )
            likes_by_user = {}
            for like in legacy_likes:
                user_id = profile_id_to_user_id.get(like.get("profile_id"))
                strain_id = like.get("strain_name") or like.get("strain_id")
                if user_id is not None and isinstance(strain_id, str) and strain_id:
                    likes_by_user.setdefault(user_id, set()).add(strain_id)

            for user in legacy_users:
                email = user.get("email")
                if not isinstance(email, str) or not email:
                    raise click.ClickException(
                        f"Legacy user {user.get('id')} has no valid email address."
                    )
                desired_feeling = user.get("desired_feeling")
                if desired_feeling == "sleepy":
                    desired_feeling = "aroused"

                legacy_profile = profile_by_user.get(user.get("id"), {})
                favorite_feelings = set(
                    parse_string_list(legacy_profile.get("favorite_feelings"))
                )
                profile = {
                    "favorite_feelings": sorted(
                        {
                            "aroused" if feeling == "sleepy" else feeling
                            for feeling in favorite_feelings
                        }
                    ),
                    "liked_strains": sorted(
                        set(parse_string_list(legacy_profile.get("liked_strains")))
                        | likes_by_user.get(user.get("id"), set()),
                        key=str.casefold,
                    ),
                }
                document = {
                    "name": user.get("name"),
                    "email": email,
                    "password": user.get("password"),
                    "date_added": user.get("date_added"),
                    "desired_feeling": desired_feeling,
                    "profile": profile,
                    "legacy_sql_id": user.get("id"),
                }
                result = user_collection.update_one(
                    {"email": email},
                    {"$setOnInsert": document},
                    upsert=True,
                )
                if result.upserted_id is None:
                    existing_users += 1
                else:
                    imported_users += 1

        imported_strains = seed_strain_catalog()
    finally:
        source_engine.dispose()

    click.echo(
        f"Imported {imported_users} users and {imported_strains} strains; "
        f"left {existing_users} existing MongoDB users unchanged."
    )


@app.cli.command("seed-strains")
def seed_strains_command():
    """Insert the local strain catalog into MongoDB without changing existing records."""
    inserted_strains = seed_strain_catalog()
    click.echo(f"Imported {inserted_strains} strains.")


def verify_user_password(user, password):
    stored_password = user.password or ""
    if stored_password.startswith(("scrypt:", "pbkdf2:")):
        try:
            return check_password_hash(stored_password, password)
        except ValueError:
            return False

    if hmac.compare_digest(stored_password, password):
        hashed_password = generate_password_hash(password)
        user_collection.update_one(
            {"_id": user.id},
            {"$set": {"password": hashed_password}},
        )
        user.password = hashed_password
        user.document["password"] = hashed_password
        return True
    return False


@login_manager.user_loader
def load_user(user_id):
    try:
        object_id = ObjectId(user_id)
    except (InvalidId, TypeError):
        return None
    ensure_user_indexes()
    document = user_collection.find_one({"_id": object_id})
    return User(document) if document else None


def get_user_by_email(email):
    ensure_user_indexes()
    document = user_collection.find_one({"email": email})
    return User(document) if document else None


def save_user_profile(user, profile):
    profile_document = {
        "favorite_feelings": sorted(set(profile.favorite_feelings)),
        "liked_strains": sorted(set(profile.liked_strains), key=str.casefold),
    }
    user_collection.update_one(
        {"_id": user.id},
        {"$set": {"profile": profile_document}},
    )
    user.document["profile"] = profile_document
    user.profile = UserProfile(profile_document)


def get_or_create_profile(user):
    profile = user.profile
    if not profile.favorite_feelings and user.desired_feeling in DESIRED_FEELINGS:
        profile.favorite_feelings = [user.desired_feeling]
        save_user_profile(user, profile)
    return user.profile


STRAIN_PAGE_SIZE = 24


def get_strain_recommendations(
    desired_feeling,
    name_query="",
    offset=0,
    limit=STRAIN_PAGE_SIZE,
):
    if desired_feeling not in DESIRED_FEELINGS:
        return []

    normalized_query = name_query.casefold()
    recommendations = []
    for strain in load_strain_catalog().values():
        normalized_name = strain.name.casefold()
        if normalized_query and normalized_query not in normalized_name:
            continue
        recommendations.append((strain, strain.scores[desired_feeling]))

    recommendations.sort(
        key=lambda recommendation: (
            not normalized_query
            or recommendation[0].name.casefold() != normalized_query,
            not recommendation[0].name.casefold().startswith(normalized_query),
            -recommendation[1],
            recommendation[0].name.casefold(),
        )
    )
    return recommendations[offset : offset + limit]


def get_requested_feeling():
    requested_feeling = request.args.get("feeling", "").strip().lower()
    return (
        requested_feeling
        if requested_feeling in DESIRED_FEELINGS
        else current_user.desired_feeling
    )


@app.route("/", methods=["GET"])
def index():
    return render_template("register.html", mode="register")


@app.route("/home", methods=["GET"])
@login_required
def home():
    profile = get_or_create_profile(current_user)
    desired_feeling = get_requested_feeling()
    search_query = request.args.get("q", "").strip()[:80]
    strain_page = get_strain_recommendations(
        desired_feeling,
        search_query,
        limit=STRAIN_PAGE_SIZE + 1,
    )
    return render_template(
        "Home.html",
        user=current_user,
        desired_feeling=desired_feeling,
        search_query=search_query,
        strains=strain_page[:STRAIN_PAGE_SIZE],
        has_more_strains=len(strain_page) > STRAIN_PAGE_SIZE,
        liked_strain_names=set(profile.liked_strains or []),
    )


@app.route("/home/strains", methods=["GET"])
@login_required
def home_strains():
    offset = request.args.get("offset", 0, type=int)
    if offset is None or offset < 0:
        abort(400)

    desired_feeling = get_requested_feeling()
    search_query = request.args.get("q", "").strip()[:80]
    strain_page = get_strain_recommendations(
        desired_feeling,
        search_query,
        offset=offset,
        limit=STRAIN_PAGE_SIZE + 1,
    )
    has_more = len(strain_page) > STRAIN_PAGE_SIZE
    strains = strain_page[:STRAIN_PAGE_SIZE]
    profile = get_or_create_profile(current_user)
    return jsonify(
        html=render_template(
            "_strain_cards.html",
            strains=strains,
            liked_strain_names=set(profile.liked_strains or []),
        ),
        has_more=has_more,
        count=len(strains),
    )


@app.route("/profile", methods=["GET", "POST"])
@login_required
def profile():
    user_profile = get_or_create_profile(current_user)
    error = None

    if request.method == "POST":
        favorite_feelings = set(request.form.getlist("favorite_feelings"))
        if not favorite_feelings:
            error = "Choose at least one favorite feeling."
        elif favorite_feelings - DESIRED_FEELINGS:
            error = "Select only the listed feelings."
        else:
            user_profile.favorite_feelings = sorted(favorite_feelings)
            save_user_profile(current_user, user_profile)
            return redirect(url_for("profile"))

    return render_template(
        "profile.html",
        user=current_user,
        profile=user_profile,
        liked_strains=get_profile_liked_strains(user_profile),
        favorite_feelings=set(user_profile.favorite_feelings),
        favorite_feelings=set(user_profile.favorite_feelings),
        feelings=FEELING_ORDER,
        error=error,
    )


@app.route("/logout", methods=["POST"])
@login_required
def logout():
    logout_user()
    session.clear()
    return redirect(url_for("login"))


@app.route("/delete-account", methods=["POST"])
@login_required
def delete_account():
    user = current_user._get_current_object()
    ensure_user_indexes()
    user_collection.delete_one({"_id": user.id})
    logout_user()
    session.clear()
    return redirect(url_for("index"))


@app.route("/likes/<string:strain_name>", methods=["POST"])
@login_required
def toggle_strain_like(strain_name):
    if get_strain_by_id(strain_name) is None:
        abort(404)

    user_profile = get_or_create_profile(current_user)
    liked_strains = set(user_profile.liked_strains or [])
    if strain_name in liked_strains:
        liked_strains.remove(strain_name)
        liked = False
    else:
        liked_strains.add(strain_name)
        liked = True
    user_profile.liked_strains = sorted(liked_strains, key=str.casefold)
    save_user_profile(current_user, user_profile)
    if request.accept_mimetypes.best == "application/json":
        return jsonify(liked=liked)
    return redirect(url_for("home"))


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email", "").strip().casefold()
        password = request.form.get("password", "")
        user = get_user_by_email(email)

        if user and verify_user_password(user, password):
            session.clear()
            login_user(user)
            return redirect(url_for("home"))

        return render_template(
            "register.html", mode="login", error="Email or password is incorrect"
        )

    return render_template("register.html", mode="login")


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        data = request.form
        name = data.get("name", "").strip()
        email = data.get("email", "").strip().casefold()
        password = data.get("password", "").strip()
        desired_feeling = data.get("desired_feeling", "").strip()

        if not (name and email and password and desired_feeling):
            return render_template(
                "register.html", mode="register", error="All fields required"
            )
        if desired_feeling not in DESIRED_FEELINGS:
            return render_template(
                "register.html", mode="register", error="Select a valid desired feeling"
            )
        if Users.query.filter_by(email=email).first():
            return render_template(
                "register.html", mode="register", error="Email already registered"
            )

        ensure_user_indexes()
        document = {
            "name": name,
            "email": email,
            "password": generate_password_hash(password),
            "date_added": datetime.now(),
            "desired_feeling": desired_feeling,
            "profile": {
                "favorite_feelings": [desired_feeling],
                "liked_strains": [],
            },
        }
        try:
            result = user_collection.insert_one(document)
        except DuplicateKeyError:
            return render_template(
                "register.html",
                mode="register",
                error="An account with that email already exists",
            )

        user = User({**document, "_id": result.inserted_id})
        session.clear()
        login_user(user)
        return redirect(url_for("home"))

    return render_template(
        "register.html", mode="register", error="All fields required"
    )


if __name__ == "__main__":
    app.run(debug=True)
