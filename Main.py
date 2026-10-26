import os
import hmac
import requests

from flask import Flask, redirect, render_template, request, session, url_for
from flask_sqlalchemy import SQLAlchemy
from datetime import datetime
from werkzeug.security import check_password_hash, generate_password_hash


app = Flask(__name__)

app.config["SQLALCHEMY_DATABASE_URI"] = os.environ.get("DATABASE_URL", "sqlite:///mydb.db")
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "dev-secret-key-change-me")
app.config["OVERPASS_URL"] = os.environ.get(
    "OVERPASS_URL", "https://overpass-api.de/api/interpreter"
)


db = SQLAlchemy(app)


class Users(db.Model):
    __tablename__ = "User-Data"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column("name", db.String(120))
    email = db.Column("email", db.String(200))
    latitude = db.Column("latitude", db.String(50))
    longitude = db.Column("longitude", db.String(50))
    password = db.Column("password", db.String(200))
    date_added = db.Column(db.DateTime)
    desired_feeling = db.Column("desired_feeling", db.String(80))

    def __init__(self, name, email, password, desired_feeling, latitude, longitude):
        self.name = name
        self.email = email
        self.password = password
        self.desired_feeling = desired_feeling
        self.latitude = latitude
        self.longitude = longitude
        self.date_added = datetime.now()


class Strain_Data(db.Model):
    __tablename__ = "Strain_Data"

    strain_name = db.Column("strain_name", db.String(120), primary_key=True)
    desired_feeling = db.Column("desired_feeling", db.String(80))
    subspecies = db.Column("subspecies", db.String(80))
    THC_Level = db.Column(db.Integer)

    def __init__(self, strain_name, desired_feeling, subspecies, THC_Level):
        self.strain_name = strain_name
        self.desired_feeling = desired_feeling
        self.subspecies = subspecies
        self.THC_Level = THC_Level


with app.app_context():
    db.create_all()


def fetch_dispensaries(latitude, longitude, radius_m=5000):
    latitude = float(latitude)
    longitude = float(longitude)
    if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
        raise ValueError("Coordinates are outside valid latitude/longitude ranges")

    query = f"""
    [out:json][timeout:25];
    (
      node(around:{int(radius_m)},{latitude},{longitude})["shop"="cannabis"];
      way(around:{int(radius_m)},{latitude},{longitude})["shop"="cannabis"];
      relation(around:{int(radius_m)},{latitude},{longitude})["shop"="cannabis"];
    );
    out center tags;
    """
    response = requests.post(
        app.config["OVERPASS_URL"],
        data={"data": query},
        headers={"User-Agent": "KielaKush/1.0"},
        timeout=30,
    )
    response.raise_for_status()

    dispensaries = []
    for element in response.json().get("elements", []):
        location = element.get("center", element)
        if "lat" not in location or "lon" not in location:
            continue

        tags = element.get("tags", {})
        dispensaries.append({
            "name": tags.get("name") or tags.get("brand") or "Cannabis dispensary",
            "lat": location["lat"],
            "lon": location["lon"],
        })

    return dispensaries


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


@app.route("/", methods=["GET"])
def index():
    return render_template("register.html", mode="register")


@app.route("/home", methods=["GET"])
def home():
    user_id = session.get("user_id")
    user = db.session.get(Users, user_id) if user_id else None
    map_latitude = -26.2041
    map_longitude = 28.0473
    dispensaries = []

    if user and user.latitude and user.longitude:
        try:
            map_latitude = float(user.latitude)
            map_longitude = float(user.longitude)
            if not (-90 <= map_latitude <= 90 and -180 <= map_longitude <= 180):
                raise ValueError("Stored coordinates are outside valid ranges")
            dispensaries = fetch_dispensaries(map_latitude, map_longitude)
        except (TypeError, ValueError):
            map_latitude, map_longitude = -26.2041, 28.0473
        except Exception:
            app.logger.exception("Failed to fetch dispensaries from Overpass")

    return render_template(
        "Home.html",
        user=user,
        dispensaries=dispensaries,
        desired_feeling=None,
        map_latitude=map_latitude,
        map_longitude=map_longitude,
    )


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email", "").strip()
        password = request.form.get("password", "")
        user = Users.query.filter_by(email=email).first()

        if user and verify_user_password(user, password):
            session.clear()
            session["user_id"] = user.id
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
        latitude = data.get("latitude", "").strip()
        longitude = data.get("longitude", "").strip()

        if not (name and email and password and desired_feeling):
            return render_template(
                "register.html", mode="register", error="All fields required"
            )

        map_latitude = None
        map_longitude = None
        try:
            if latitude and longitude:
                map_latitude = float(latitude)
                map_longitude = float(longitude)
                if not (-90 <= map_latitude <= 90 and -180 <= map_longitude <= 180):
                    map_latitude = map_longitude = None
        except ValueError:
            map_latitude = map_longitude = None

        user = Users(
            name,
            email,
            generate_password_hash(password),
            desired_feeling,
            str(map_latitude) if map_latitude is not None else None,
            str(map_longitude) if map_longitude is not None else None,
        )
        db.session.add(user)
        db.session.commit()
        session.clear()
        session["user_id"] = user.id

        dispensaries = []
        if map_latitude is not None and map_longitude is not None:
            try:
                dispensaries = fetch_dispensaries(map_latitude, map_longitude)
            except Exception:
                app.logger.exception("Failed to fetch dispensaries from Overpass")

        return render_template(
            "Home.html",
            user=user,
            dispensaries=dispensaries,
            desired_feeling=desired_feeling,
            map_latitude=map_latitude if map_latitude is not None else -26.2041,
            map_longitude=map_longitude if map_longitude is not None else 28.0473,
        )

    return render_template("register.html", mode="register", error="All fields required")


if __name__ == "__main__":
    app.run(debug=True)