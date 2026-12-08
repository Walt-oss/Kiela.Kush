import io
import json
import os
import hmac
import uuid
from functools import lru_cache
from pathlib import Path
from dataclasses import dataclass
import pymongo
from pymongo import MongoClient

import click
from dotenv import load_dotenv
from google.api_core.exceptions import NotFound
from google.cloud import storage
from flask import (
    Flask,
    abort,
    current_app,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    send_from_directory,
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
from flask_sqlalchemy import SQLAlchemy
from PIL import Image, UnidentifiedImageError
from werkzeug.utils import secure_filename
from werkzeug.security import check_password_hash, generate_password_hash
from sqlalchemy import Computed, MetaData, Table, event, inspect, select
from sqlalchemy.engine import URL
from sqlalchemy.exc import IntegrityError


load_dotenv(Path(__file__).resolve().with_name(".env"))

app = Flask(__name__)
database_url = os.getenv("DATABASE_URL")
cloud_sql_connection_name = os.getenv("CLOUD_SQL_CONNECTION_NAME")
if (
    not database_url
    and os.getenv("K_SERVICE")
    and cloud_sql_connection_name
):
    db_name = os.getenv("DB_NAME")
    db_user = os.getenv("DB_USER")
    db_password = os.getenv("DB_PASSWORD")
    if not all((db_name, db_user, db_password)):
        raise RuntimeError(
            "DB_NAME, DB_USER, and DB_PASSWORD must be set when using Cloud SQL"
        )
    database_url = URL.create(
        "mysql+pymysql",
        username=db_user,
        password=db_password,
        database=db_name,
        query={
            "unix_socket": f"/cloudsql/{cloud_sql_connection_name}",
        },
    )
if not database_url:
    raise RuntimeError(
        "Set DATABASE_URL, or configure CLOUD_SQL_CONNECTION_NAME, DB_NAME, "
        "DB_USER, and DB_PASSWORD on Cloud Run"
    )

secret_key = os.getenv("SECRET_KEY")
if not secret_key:
    raise RuntimeError("SECRET_KEY must be set in the environment or .env file")

cluster = MongoClient(os.getenv("MONGO_URI"))
db = cluster["User-Data"]
collection = db["User-Data"]

app.config.update(
    SQLALCHEMY_DATABASE_URI=database_url,
    SECRET_KEY=secret_key,
    PROFILE_PHOTO_BUCKET=os.getenv("PROFILE_PHOTO_BUCKET") or None,
    PROFILE_PHOTO_FOLDER=os.getenv(
        "PROFILE_PHOTO_LOCAL_DIR",
        os.path.join(app.instance_path, "profile_photos"),
    ),
    MAX_CONTENT_LENGTH=int(os.getenv("MAX_CONTENT_LENGTH", str(2 * 1024 * 1024))),
)
if os.getenv("K_SERVICE") and not app.config["PROFILE_PHOTO_BUCKET"]:
    raise RuntimeError("PROFILE_PHOTO_BUCKET must be set when running on Cloud Run")

ALLOWED_PROFILE_PHOTO_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}
PROFILE_PHOTO_FORMATS = {
    ".jpg": "JPEG",
    ".jpeg": "JPEG",
    ".png": "PNG",
    ".webp": "WEBP",
}
PROFILE_PHOTO_MIME_TYPES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
}

login_manager = LoginManager()
login_manager.login_view = "login"
login_manager.init_app(app)

db = SQLAlchemy(app)


class Users(UserMixin, db.Model):
    __tablename__ = "users"

    id = db.Column(
        db.BigInteger().with_variant(db.Integer, "sqlite"),
        primary_key=True,
        autoincrement=True,
    )
    user_data = db.Column(db.JSON, nullable=False)
    email = db.Column(
        db.String(254),
        Computed(
            "JSON_UNQUOTE(JSON_EXTRACT(user_data, '$.email'))",
            persisted=True,
        ),
        nullable=False,
        unique=True,
    )
    photo = db.relationship(
        "UserProfilePhoto",
        back_populates="user",
        uselist=False,
        cascade="all, delete-orphan",
    )

    def __init__(self, user_data):
        self.user_data = user_data

    def _get_value(self, key, default=None):
        return (self.user_data or {}).get(key, default)

    def _set_value(self, key, value):
        updated_data = dict(self.user_data or {})
        updated_data[key] = value
        self.user_data = updated_data

    @property
    def name(self):
        return self._get_value("full_name", "")

    @name.setter
    def name(self, value):
        self._set_value("full_name", value)

    @property
    def password(self):
        return self._get_value("password_hash", "")

    @password.setter
    def password(self, value):
        self._set_value("password_hash", value)

    @property
    def desired_feeling(self):
        return self._get_value("desired_feeling", "")

    @desired_feeling.setter
    def desired_feeling(self, value):
        self._set_value("desired_feeling", value)

    @property
    def favorite_feelings(self):
        return list(self._get_value("favorite_feelings", []))

    @favorite_feelings.setter
    def favorite_feelings(self, values):
        self._set_value("favorite_feelings", list(values))

    @property
    def liked_strains(self):
        return list(self._get_value("liked_strains", []))

    @liked_strains.setter
    def liked_strains(self, values):
        self._set_value("liked_strains", list(values))

    @property
    def profile_photo(self):
        return self.photo.object_key if self.photo else None

    @profile_photo.setter
    def profile_photo(self, value):
        if value is None:
            self.photo = None
        elif self.photo is None:
            self.photo = UserProfilePhoto(object_key=value)
        else:
            self.photo.object_key = value

    @property
    def profile(self):
        return self


class UserProfilePhoto(db.Model):
    __tablename__ = "user_profile_photos"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.BigInteger().with_variant(db.Integer, "sqlite"),
        db.ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    object_key = db.Column(db.String(255), nullable=False)
    user = db.relationship("Users", back_populates="photo")


FEELING_ORDER = (
    "euphoric",
    "relaxed",
    "creative",
    "energetic",
    "focused",
    "aroused",
)
DESIRED_FEELINGS = set(FEELING_ORDER)

STRAIN_CATALOG_PATH = (
    Path(__file__).resolve().parent / "data" / "strain_scores.json"
)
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


@lru_cache(maxsize=1)
def load_strain_catalog():
    catalog = json.loads(STRAIN_CATALOG_PATH.read_text(encoding="utf-8"))
    if catalog.get("schema_version") != STRAIN_CATALOG_SCHEMA_VERSION:
        raise RuntimeError("Unsupported strain catalog schema version")
    if catalog.get("feelings") != list(FEELING_ORDER):
        raise RuntimeError("Strain catalog feelings do not match the application")

    strains = {}
    for strain_id, record in catalog.get("strains", {}).items():
        if not isinstance(record, dict) or record.get("id") != strain_id:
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
        if any(not isinstance(score, int) or not 0 <= score <= 10 for score in scores.values()):
            raise RuntimeError(f"Invalid score value for strain: {strain_id}")
        strains[strain_id] = ScoredStrain(
            id=strain_id,
            name=name,
            subspecies=subspecies,
            scores=scores,
        )
    return strains


def get_strain_by_id(strain_id):
    return load_strain_catalog().get(strain_id)


def get_profile_liked_strains(profile):
    catalog = load_strain_catalog()
    return [
        catalog[strain_id]
        for strain_id in sorted(profile.liked_strains or [], key=str.casefold)
        if strain_id in catalog
    ]

@app.cli.command("migrate-legacy-users-to-json")
def migrate_legacy_users_to_json_command():
    """Copy legacy account and profile data into the users JSON table."""
    inspector = inspect(db.engine)
    tables = set(inspector.get_table_names())
    if "User-Data" not in tables:
        print("No legacy user table found; nothing to migrate.")
        return

    metadata = MetaData()
    legacy_users = Table("User-Data", metadata, autoload_with=db.engine)
    legacy_profiles = (
        Table("User_Profile", metadata, autoload_with=db.engine)
        if "User_Profile" in tables
        else None
    )
    legacy_favorites = (
        Table("Profile_Favorite_Feeling", metadata, autoload_with=db.engine)
        if "Profile_Favorite_Feeling" in tables
        else None
    )
    legacy_likes = (
        Table("Profile_Liked_Strain", metadata, autoload_with=db.engine)
        if "Profile_Liked_Strain" in tables
        else None
    )

    with db.engine.connect() as connection:
        user_rows = connection.execute(select(legacy_users)).mappings().all()
        profile_rows = (
            connection.execute(select(legacy_profiles)).mappings().all()
            if legacy_profiles is not None
            else []
        )
        favorite_rows = (
            connection.execute(select(legacy_favorites)).mappings().all()
            if legacy_favorites is not None
            else []
        )
        like_rows = (
            connection.execute(select(legacy_likes)).mappings().all()
            if legacy_likes is not None
            else []
        )

    profiles_by_user = {row["user_id"]: row for row in profile_rows}
    favorites_by_profile = {}
    for row in favorite_rows:
        favorites_by_profile.setdefault(row["profile_id"], set()).add(
            row["feeling"]
        )
    likes_by_profile = {}
    for row in like_rows:
        likes_by_profile.setdefault(row["profile_id"], set()).add(
            row["strain_name"]
        )

    for user in Users.query.all():
        user_data = dict(user.user_data or {})
        photo_key = user_data.pop("profile_photo_object_key", None)
        user_data.pop("profile_photo", None)
        if photo_key and not user.profile_photo:
            user.profile_photo = photo_key
        if user_data != user.user_data:
            user.user_data = user_data

    migrated = 0
    for row in user_rows:
        email = (row["email"] or "").strip().casefold()
        if not email or Users.query.filter_by(email=email).first():
            continue

        profile = profiles_by_user.get(row["id"], {})
        desired_feeling = row["desired_feeling"] or ""
        if desired_feeling == "sleepy":
            desired_feeling = "aroused"
        favorite_feelings = favorites_by_profile.get(profile.get("id"), set())
        favorite_feelings = {
            "aroused" if feeling == "sleepy" else feeling
            for feeling in favorite_feelings
        }
        if not favorite_feelings and desired_feeling in DESIRED_FEELINGS:
            favorite_feelings.add(desired_feeling)

        liked_strains = set(profile.get("liked_strains") or [])
        liked_strains.update(likes_by_profile.get(profile.get("id"), set()))
        user = Users(
            user_data={
                "full_name": row["name"] or "",
                "email": email,
                "password_hash": row["password"] or "",
                "desired_feeling": desired_feeling,
                "favorite_feelings": sorted(favorite_feelings),
                "liked_strains": sorted(liked_strains, key=str.casefold),
            }
        )
        user.profile_photo = profile.get("profile_photo")
        db.session.add(user)
        migrated += 1

    db.session.commit()
    print(f"Copied {migrated} legacy users; legacy tables were left unchanged.")


with app.app_context():
    if db.engine.dialect.name == "sqlite":
        @event.listens_for(db.engine, "connect")
        def register_json_unquote(connection, connection_record):
            connection.create_function(
                "JSON_UNQUOTE",
                1,
                lambda value: value,
                deterministic=True,
            )

    db.create_all()
    for user in Users.query.all():
        if user.desired_feeling == "sleepy":
            user.desired_feeling = "aroused"
        if "sleepy" in user.favorite_feelings:
            user.favorite_feelings = sorted(
                {
                    "aroused" if feeling == "sleepy" else feeling
                    for feeling in user.favorite_feelings
                }
            )
    db.session.commit()


def verify_user_password(user, password):
    stored_password = user.password or ""
    if stored_password.startswith(("scrypt:", "pbkdf2:")):
        try:
            return check_password_hash(stored_password, password)
        except ValueError:
            return False

    if hmac.compare_digest(stored_password, password):
        user.password = generate_password_hash(password)
        db.session.commit()
        return True
    return False

@login_manager.user_loader
def load_user(user_id):
    try:
        user_id = int(user_id)
    except (TypeError, ValueError):
        return None
    return db.session.get(Users, user_id)


def get_or_create_profile(user):
    profile = user.profile
    if not profile.favorite_feelings and user.desired_feeling in DESIRED_FEELINGS:
        profile.favorite_feelings = [user.desired_feeling]
        db.session.commit()
    return profile


@lru_cache(maxsize=1)
def get_storage_client():
    return storage.Client()


def store_profile_photo(upload, filename, content_type):
    object_key = f"profile-photos/{filename}"
    bucket_name = current_app.config["PROFILE_PHOTO_BUCKET"]
    if bucket_name:
        blob = get_storage_client().bucket(bucket_name).blob(object_key)
        upload.stream.seek(0)
        blob.upload_from_file(
            upload.stream,
            content_type=content_type,
            rewind=True,
        )
    else:
        os.makedirs(current_app.config["PROFILE_PHOTO_FOLDER"], exist_ok=True)
        upload.save(
            os.path.join(
                current_app.config["PROFILE_PHOTO_FOLDER"],
                filename,
            )
        )
    return object_key


def remove_profile_photo(object_key):
    if not object_key:
        return

    bucket_name = current_app.config["PROFILE_PHOTO_BUCKET"]
    if bucket_name:
        try:
            get_storage_client().bucket(bucket_name).blob(object_key).delete()
        except NotFound:
            pass
        return

    photo_path = os.path.join(
        current_app.config["PROFILE_PHOTO_FOLDER"],
        os.path.basename(object_key),
    )
    try:
        os.remove(photo_path)
    except FileNotFoundError:
        pass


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
        recommendations.append(
            (strain, strain.scores[desired_feeling])
        )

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
        upload = request.files.get("profile_photo")
        extension = (
            os.path.splitext(secure_filename(upload.filename))[1].lower()
            if upload and upload.filename
            else ""
        )

        if not favorite_feelings:
            error = "Choose at least one favorite feeling."
        elif favorite_feelings - DESIRED_FEELINGS:
            error = "Select only the listed feelings."
        elif extension and extension not in ALLOWED_PROFILE_PHOTO_EXTENSIONS:
            error = "Choose a JPG, PNG, or WebP profile photo."
        elif extension:
            try:
                with Image.open(upload.stream) as image:
                    image.verify()
                    if image.format != PROFILE_PHOTO_FORMATS[extension]:
                        error = "The photo contents do not match the selected file type."
            except (UnidentifiedImageError, OSError, Image.DecompressionBombError):
                error = "Upload a valid JPG, PNG, or WebP image."
            finally:
                upload.stream.seek(0)

        if error is None:
            previous_photo = user_profile.profile_photo
            user_profile.favorite_feelings = sorted(favorite_feelings)

            if extension:
                filename = f"{uuid.uuid4().hex}{extension}"
                user_profile.profile_photo = store_profile_photo(
                    upload,
                    filename,
                    PROFILE_PHOTO_MIME_TYPES[extension],
                )
            elif request.form.get("remove_profile_photo") == "1":
                user_profile.profile_photo = None

            db.session.commit()
            if previous_photo != user_profile.profile_photo:
                remove_profile_photo(previous_photo)
            return redirect(url_for("profile"))

    return render_template(
        "profile.html",
        user=current_user,
        profile=user_profile,
        liked_strains=get_profile_liked_strains(user_profile),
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
    user_profile = get_or_create_profile(user)
    profile_photo = user_profile.profile_photo

    db.session.delete(user)
    db.session.commit()
    logout_user()
    session.clear()
    remove_profile_photo(profile_photo)
    return redirect(url_for("index"))


@app.route("/profile/photo")
@login_required
def profile_photo():
    user_profile = get_or_create_profile(current_user)
    object_key = user_profile.profile_photo
    if not object_key:
        abort(404)

    bucket_name = current_app.config["PROFILE_PHOTO_BUCKET"]
    if bucket_name:
        blob = get_storage_client().bucket(bucket_name).blob(object_key)
        try:
            photo = blob.download_as_bytes()
        except NotFound:
            abort(404)
        response = send_file(
            io.BytesIO(photo),
            mimetype=blob.content_type or "application/octet-stream",
        )
    else:
        response = send_from_directory(
            current_app.config["PROFILE_PHOTO_FOLDER"],
            os.path.basename(object_key),
        )

    response.headers["Cache-Control"] = "private, no-store"
    return response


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
    db.session.commit()
    if request.accept_mimetypes.best == "application/json":
        return jsonify(liked=liked)
    return redirect(url_for("home"))


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email", "").strip().casefold()
        password = request.form.get("password", "")
        user = Users.query.filter_by(email=email).first()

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

        user = Users(
            user_data={
                "full_name": name,
                "email": email,
                "password_hash": generate_password_hash(password),
                "desired_feeling": desired_feeling,
                "favorite_feelings": [desired_feeling],
                "liked_strains": [],
            }
        )
        db.session.add(user)
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            return render_template(
                "register.html", mode="register", error="Email already registered"
            )
        session.clear()
        login_user(user)
        return redirect(url_for("home"))

    return render_template("register.html", mode="register", error="All fields required")


if __name__ == "__main__":
    app.run(debug=True)