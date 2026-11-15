import csv
import hashlib
import io
import os
import hmac
import uuid
from functools import lru_cache
from pathlib import Path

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
from datetime import datetime
from PIL import Image, UnidentifiedImageError
from werkzeug.utils import secure_filename
from werkzeug.security import check_password_hash, generate_password_hash


load_dotenv(Path(__file__).resolve().with_name(".env"))

app = Flask(__name__)
database_url = os.getenv("DATABASE_URL")
if not database_url:
    raise RuntimeError("DATABASE_URL must be set in the environment or .env file")

secret_key = os.getenv("SECRET_KEY")
if not secret_key:
    raise RuntimeError("SECRET_KEY must be set in the environment or .env file")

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
    __tablename__ = "User-Data"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column("name", db.String(120))
    email = db.Column("email", db.String(200))
    password = db.Column("password", db.String(200))
    date_added = db.Column(db.DateTime)
    desired_feeling = db.Column("desired_feeling", db.String(80))
    profile = db.relationship(
        "UserProfile",
        back_populates="user",
        uselist=False,
        cascade="all, delete-orphan",
    )

    def __init__(self, name, email, password, desired_feeling):
        self.name = name
        self.email = email
        self.password = password
        self.desired_feeling = desired_feeling
        self.date_added = datetime.now()


class Strain_Data(db.Model):
    __tablename__ = "Strain_Data"

    strain_name = db.Column("strain_name", db.String(120), primary_key=True)
    subspecies = db.Column("subspecies", db.String(80))
    THC_Level = db.Column(db.Integer)

    def __init__(self, strain_name, subspecies, THC_Level):
        self.strain_name = strain_name
        self.subspecies = subspecies
        self.THC_Level = THC_Level


class Strain_Feeling_Score(db.Model):
    __tablename__ = "Strain_Feeling_Score"

    strain_name = db.Column(
        db.String(120),
        db.ForeignKey("Strain_Data.strain_name"),
        primary_key=True,
    )
    desired_feeling = db.Column(db.String(80), primary_key=True)
    score = db.Column(db.Integer, nullable=False)


class StrainDatasetImport(db.Model):
    __tablename__ = "Strain_Dataset_Import"

    source = db.Column(db.String(120), primary_key=True)
    version = db.Column(db.String(120), nullable=False)


profile_liked_strains = db.Table(
    "Profile_Liked_Strain",
    db.Column(
        "profile_id",
        db.Integer,
        db.ForeignKey("User_Profile.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    db.Column(
        "strain_name",
        db.String(120),
        db.ForeignKey("Strain_Data.strain_name", ondelete="CASCADE"),
        primary_key=True,
    ),
)


class ProfileFavoriteFeeling(db.Model):
    __tablename__ = "Profile_Favorite_Feeling"

    profile_id = db.Column(
        db.Integer,
        db.ForeignKey("User_Profile.id", ondelete="CASCADE"),
        primary_key=True,
    )
    feeling = db.Column(db.String(80), primary_key=True)
    profile = db.relationship("UserProfile", back_populates="favorite_feelings")


class UserProfile(db.Model):
    __tablename__ = "User_Profile"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer,
        db.ForeignKey("User-Data.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    profile_photo = db.Column(db.String(255))
    user = db.relationship("Users", back_populates="profile")
    favorite_feelings = db.relationship(
        ProfileFavoriteFeeling,
        back_populates="profile",
        cascade="all, delete-orphan",
        order_by=ProfileFavoriteFeeling.feeling,
    )
    liked_strains = db.relationship(
        Strain_Data,
        secondary=profile_liked_strains,
        order_by=Strain_Data.strain_name,
    )


FEELING_ORDER = (
    "euphoric",
    "relaxed",
    "creative",
    "energetic",
    "focused",
    "aroused",
)
DESIRED_FEELINGS = set(FEELING_ORDER)

STRAIN_EFFECT_SYNONYMS = {
    "euphoric": {"happy", "uplifted"},
    "relaxed": {"sleepy"},
    "creative": {"creativity"},
    "energetic": {"talkative", "uplifted"},
    "focused": set(),
    "aroused": {"horny", "tingly"},
}
STRAIN_DATASET_PATH = (
    Path(__file__).resolve().parent
    / "data"
    / "strains-kushy_api.2017-11-14.csv"
)
STRAIN_DATASET_SOURCE = "kushy-strains-2017-11-14"
STRAIN_SCORE_MODEL_VERSION = "effect-labels-v1"
VALID_SUBSPECIES = {"Hybrid", "Indica", "Sativa"}


STRAIN_SEED_DATA = (
    ("Gelato", "Hybrid", 20),
    ("Mimosa", "Hybrid", 23),
    ("White Runtz", "Hybrid", 22),
    ("Wedding Cake", "Hybrid", 22),
    ("Granddaddy Purple", "Indica", 18),
    ("Northern Lights", "Indica", 18),
    ("Bubba Kush", "Indica", 17),
    ("Purple Kush", "Indica", 19),
    ("Blue Dream", "Sativa", 21),
    ("Jack Herer", "Sativa", 20),
    ("Pineapple Express", "Hybrid", 20),
    ("Strawberry Cough", "Sativa", 18),
    ("Sour Diesel", "Sativa", 22),
    ("Tangie", "Sativa", 19),
    ("Super Lemon Haze", "Sativa", 20),
    ("Durban Poison", "Sativa", 20),
    ("Harlequin", "Hybrid", 10),
    ("ACDC", "Hybrid", 1),
    ("Cannatonic", "Hybrid", 6),
    ("Dutch Treat", "Hybrid", 18),
    ("Afghan Kush", "Indica", 17),
    ("Purple Punch", "Indica", 20),
    ("9 Pound Hammer", "Indica", 18),
    ("Blackberry Kush", "Indica", 18),
)


def score_effect_labels(effect_labels):
    normalized_labels = {
        label.strip().casefold()
        for label in effect_labels
        if label.strip() and label.strip().casefold() != "null"
    }
    return {
        feeling: (
            10
            if feeling in normalized_labels
            else 8
            if STRAIN_EFFECT_SYNONYMS[feeling] & normalized_labels
            else 1
        )
        for feeling in FEELING_ORDER
    }


def import_strain_dataset(force=False):
    dataset_bytes = STRAIN_DATASET_PATH.read_bytes()
    dataset_version = (
        f"{hashlib.sha256(dataset_bytes).hexdigest()}:{STRAIN_SCORE_MODEL_VERSION}"
    )
    existing_import = db.session.get(StrainDatasetImport, STRAIN_DATASET_SOURCE)
    if not force and existing_import and existing_import.version == dataset_version:
        return

    db.session.commit()
    strains_by_key = {}
    with STRAIN_DATASET_PATH.open(encoding="utf-8-sig", newline="") as dataset_file:
        for row in csv.DictReader(dataset_file):
            name = (row.get("name") or "").strip()
            if not name or name.casefold() == "null":
                continue

            key = name.casefold()
            strain = strains_by_key.setdefault(
                key,
                {
                    "name": name,
                    "subspecies": None,
                    "effects": set(),
                },
            )
            subspecies = (row.get("type") or "").strip().title()
            if subspecies in VALID_SUBSPECIES:
                strain["subspecies"] = subspecies
            strain["effects"].update(
                effect.strip()
                for effect in (row.get("effects") or "").split(",")
                if effect.strip() and effect.strip().casefold() != "null"
            )

    existing_strains = {
        name.casefold(): name
        for name in db.session.scalars(db.select(Strain_Data.strain_name))
    }
    new_strains = [
        {
            "strain_name": data["name"],
            "subspecies": data["subspecies"],
            "THC_Level": None,
        }
        for key, data in strains_by_key.items()
        if key not in existing_strains
    ]
    for batch_start in range(0, len(new_strains), 1000):
        db.session.execute(
            db.insert(Strain_Data),
            new_strains[batch_start : batch_start + 1000],
        )

    all_strain_names = list(db.session.scalars(db.select(Strain_Data.strain_name)))
    scores = []
    for strain_name in all_strain_names:
        dataset_strain = strains_by_key.get(strain_name.casefold())
        strain_scores = score_effect_labels(
            dataset_strain["effects"] if dataset_strain else ()
        )
        scores.extend(
            {
                "strain_name": strain_name,
                "desired_feeling": feeling,
                "score": strain_scores[feeling],
            }
            for feeling in FEELING_ORDER
        )

    db.session.query(Strain_Feeling_Score).delete(synchronize_session=False)
    for batch_start in range(0, len(scores), 1000):
        db.session.execute(
            db.insert(Strain_Feeling_Score),
            scores[batch_start : batch_start + 1000],
        )

    if existing_import is None:
        existing_import = StrainDatasetImport(source=STRAIN_DATASET_SOURCE)
        db.session.add(existing_import)
    existing_import.version = dataset_version
    db.session.commit()


@app.cli.command("seed-strains")
@click.option("--force", is_flag=True, help="Rebuild all scores using the current mapping.")
def seed_strains_command(force):
    """Import the licensed strain catalog and regenerate all feeling scores."""
    import_strain_dataset(force=force)
    strain_count = db.session.query(Strain_Data).count()
    score_count = db.session.query(Strain_Feeling_Score).count()
    print(f"Imported {strain_count} strains and {score_count} feeling scores.")


with app.app_context():
    db.create_all()
    for strain_name, subspecies, thc_level in STRAIN_SEED_DATA:
        if db.session.get(Strain_Data, strain_name) is None:
            db.session.add(Strain_Data(strain_name, subspecies, thc_level))
    db.session.flush()
    db.session.commit()

    db.session.execute(
        db.update(Users)
        .where(Users.desired_feeling == "sleepy")
        .values(desired_feeling="aroused")
    )
    legacy_favorites = ProfileFavoriteFeeling.query.filter_by(feeling="sleepy").all()
    for favorite in legacy_favorites:
        existing_aroused = ProfileFavoriteFeeling.query.filter_by(
            profile_id=favorite.profile_id,
            feeling="aroused",
        ).first()
        if existing_aroused:
            db.session.delete(favorite)
        else:
            favorite.feeling = "aroused"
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
    if profile is None:
        profile = UserProfile(user=user)
        if user.desired_feeling in DESIRED_FEELINGS:
            profile.favorite_feelings.append(
                ProfileFavoriteFeeling(feeling=user.desired_feeling)
            )
        db.session.add(profile)
        db.session.commit()
    elif (
        not profile.favorite_feelings
        and user.desired_feeling in DESIRED_FEELINGS
    ):
        profile.favorite_feelings.append(
            ProfileFavoriteFeeling(feeling=user.desired_feeling)
        )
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

    query = (
        db.session.query(Strain_Data, Strain_Feeling_Score.score)
        .join(Strain_Feeling_Score)
        .filter(Strain_Feeling_Score.desired_feeling == desired_feeling)
    )
    if name_query:
        escaped_query = (
            name_query.replace("\\", "\\\\")
            .replace("%", "\\%")
            .replace("_", "\\_")
        )
        exact_match = Strain_Data.strain_name.ilike(
            escaped_query, escape="\\"
        )
        prefix_match = Strain_Data.strain_name.ilike(
            f"{escaped_query}%", escape="\\"
        )
        query = query.filter(
            Strain_Data.strain_name.ilike(f"%{escaped_query}%", escape="\\")
        )
        query = query.order_by(
            exact_match.desc(),
            prefix_match.desc(),
            Strain_Feeling_Score.score.desc(),
            Strain_Data.strain_name.asc(),
        )
    else:
        query = query.order_by(
            Strain_Feeling_Score.score.desc(),
            Strain_Data.strain_name.asc(),
        )

    return query.offset(offset).limit(limit).all()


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
        liked_strain_names={strain.strain_name for strain in profile.liked_strains},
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
            liked_strain_names={
                strain.strain_name for strain in profile.liked_strains
            },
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
            user_profile.favorite_feelings.clear()
            user_profile.favorite_feelings.extend(
                ProfileFavoriteFeeling(feeling=feeling)
                for feeling in sorted(favorite_feelings)
            )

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
        favorite_feelings={
            entry.feeling for entry in user_profile.favorite_feelings
        },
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
    strain = db.session.get(Strain_Data, strain_name)
    if strain is None:
        abort(404)

    user_profile = get_or_create_profile(current_user)
    if strain in user_profile.liked_strains:
        user_profile.liked_strains.remove(strain)
        liked = False
    else:
        user_profile.liked_strains.append(strain)
        liked = True
    db.session.commit()
    if request.accept_mimetypes.best == "application/json":
        return jsonify(liked=liked)
    return redirect(url_for("home"))


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email", "").strip()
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
        email = data.get("email", "").strip()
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

        user = Users(
            name,
            email,
            generate_password_hash(password),
            desired_feeling,
        )
        profile = UserProfile(user=user)
        profile.favorite_feelings.append(
            ProfileFavoriteFeeling(feeling=desired_feeling)
        )
        db.session.add(user)
        db.session.add(profile)
        db.session.commit()
        session.clear()
        login_user(user)
        return redirect(url_for("home"))

    return render_template("register.html", mode="register", error="All fields required")


if __name__ == "__main__":
    app.run(debug=True)