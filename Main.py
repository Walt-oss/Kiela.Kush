import os
import hmac

from flask import Flask, redirect, render_template, request, session, url_for
from flask_sqlalchemy import SQLAlchemy
from datetime import datetime
from werkzeug.security import check_password_hash, generate_password_hash


app = Flask(__name__)

app.config["SQLALCHEMY_DATABASE_URI"] = os.environ.get("DATABASE_URL", "sqlite:///mydb.db")
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "dev-secret-key-change-me")


db = SQLAlchemy(app)


class Users(db.Model):
    __tablename__ = "User-Data"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column("name", db.String(120))
    email = db.Column("email", db.String(200))
    password = db.Column("password", db.String(200))
    date_added = db.Column(db.DateTime)
    desired_feeling = db.Column("desired_feeling", db.String(80))

    def __init__(self, name, email, password, desired_feeling):
        self.name = name
        self.email = email
        self.password = password
        self.desired_feeling = desired_feeling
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
    return render_template(
        "Home.html",
        user=user,
        desired_feeling=None,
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

        if not (name and email and password and desired_feeling):
            return render_template(
                "register.html", mode="register", error="All fields required"
            )

        user = Users(
            name,
            email,
            generate_password_hash(password),
            desired_feeling,
        )
        db.session.add(user)
        db.session.commit()
        session.clear()
        session["user_id"] = user.id

        return render_template(
            "Home.html",
            user=user,
            desired_feeling=desired_feeling,
        )

    return render_template("register.html", mode="register", error="All fields required")


if __name__ == "__main__":
    app.run(debug=True)