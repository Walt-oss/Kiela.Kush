import json
import urllib.parse
import urllib.request
import os

from flask import Flask, render_template, request
from flask_sqlalchemy import SQLAlchemy
from datetime import datetime


app = Flask(__name__)

app.config["SQLALCHEMY_DATABASE_URI"] = os.environ.get("DATABASE_URL", "sqlite:///mydb.db")
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "dev-secret-key-change-me")
app.config["MAPBOX_ACCESS_TOKEN"] = os.environ.get("MAPBOX_ACCESS_TOKEN", os.environ.get("MAPBOX_TOKEN", ""))


@app.context_processor
def inject_env_vars():
    return {
        "MAPBOX_ACCESS_TOKEN": app.config["MAPBOX_ACCESS_TOKEN"],
    }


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


@app.route("/", methods=["GET"])
def index():
    return render_template("register.html")


@app.route("/home", methods=["GET"])
def home():
    return render_template("Home.html", user=None, dispensaries=[], desired_feeling=None)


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
            return render_template("register.html", error="All fields required")

        user = Users(name, email, password, desired_feeling, latitude or None, longitude or None)
        db.session.add(user)
        db.session.commit()

        dispensaries = []
        if latitude and longitude:
            try:
                dispensaries = fetch_dispensaries(float(latitude), float(longitude))
            except Exception:
                app.logger.exception("Failed to fetch nearby dispensaries")

        # ─── JINJA2 → MAPBOX HANDOFF ────────────────────────────────────────────
        # user.latitude and user.longitude are passed here to Home.html.
        # Jinja2 injects them into the JavaScript as USER_LAT and USER_LNG,
        # which Mapbox GL JS uses to center the map and query nearby dispensaries.
        # See: Home.html → const USER_LNG / const USER_LAT
        # ────────────────────────────────────────────────────────────────────────
        return render_template(
            "Home.html",
            user=user,
            dispensaries=dispensaries,
            desired_feeling=desired_feeling,
        )

    return render_template("register.html", error="All fields required")


if __name__ == "__main__":
    app.run(debug=True)