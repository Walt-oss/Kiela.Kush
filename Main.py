from flask import Flask, render_template, request, redirect, url_for
from sqlalchemy import create_engine, Integer, String, ForeignKey, Column
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import Session
from flask_sqlalchemy import SQLAlchemy
from datetime import datetime
from sqlalchemy import select
from overpassify import overpassify




app = Flask(__name__)

#User Data (Objects)

#Database config
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///mydb.db'
app.config['SECRET_KEY'] = "my super secret database"

#Initialize database [user-data]
db = SQLAlchemy(app)


class Users(db.Model):
    __tablename__= "User-Data"
    
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column("name", db.String)
    email = db.Column("email", db.String)
    latitude = db.Column("latitude", db.String)
    longitude = db.Column('longitude', db.String)
    password = db.Column("password", db.String)
    date_added = db.Column(db.DateTime)
    desired_feeling = db.Column("desired_feeling", db.String)

    def __init__(self, name, email, location, password, desired_feeling, latitude, longitude):
        self.name = name
        self.email = email
        self.latitude = latitude
        self.longitude = longitude
        self.password = password  
        self.desired_feeling = desired_feeling 
        self.date_added = datetime.now()
        
        
#Strain_Database for querying strains based on user feeling
    
class Strain_Data(db.Model):
     __tablename__ = "Strain_Data"
     
     strain_name = db.Column("strain_name", db.String, primary_key=True)
     desired_feeling = db.Column("desired_feeling", db.String)
     subspecies = db.Column("subspecies", db.String)
     THC_Level = db.Column(db.Integer)
     
     def __init__(self, strain_name, desired_feeling, subspecies, THC_Level):
         self.strain_name = strain_name
         self.desired_feeling = desired_feeling
         self.subspecies = subspecies
         self.THC_Level = THC_Level 
         

    
        
with app.app_context():
    db.create_all()

#View funct for the register page
@app.route('/', methods=['GET','POST'])
def index():
   if request.method == 'GET':
       return render_template('register.html') 

#View funct for the home/results page
@app.route('/home')
def home():  
    return render_template('Home.html')

#User form submission handling & rendering recommendations
@app.route('/register', methods=['POST', 'GET'])
def register():
    if request.method == 'POST':
        data     = request.form 
        name     = data.get('name')
        email    = data.get('email')
        latitude = data.get('latitude')
        longitude = data.get('longitude')
        password = data.get('password')
        desired_feeling = data.get('desired_state')
        if name and email and password and desired_feeling and latitude and longitude:
            new_user = Users(name, email, password, desired_feeling)
            db.session.add(new_user)
            db.session.commit()
        return render_template('Home.html')
    else:
        return render_template('register.html', error="All fields required")
    
#Display Map Route + Overpass API
@app.route('/home', method=['GET', 'POST'])
def reload_results_with_map():
    if request == "POST":
        data = request.form
        latitude = data.get('latitude')
        longitude = data.get('longitude')
        #fetch command
        if latitude and longitude():
        
         dispensaries = fetch_dispensaries(float(latitude), (float(longitude)))
         
        else: 
            dispensaries[""]
            
    query = fetch_dispensaries = node["shop"="cannabis"](around:8000, lat, lon);

if __name__ == '__main__':
    app.run(debug=True)