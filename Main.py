from flask import Flask, render_template, request, redirect, url_for
from sqlalchemy import create_engine, Integer, String, ForeignKey, Column
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import Session
from flask_sqlalchemy import SQLAlchemy
from datetime import datetime
from sqlalchemy import select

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
    location = db.Column("location", db.String)
    password = db.Column("password", db.String)
    date_added = db.Column(db.DateTime)
    desired_feeling = db.Column("desired_feeling", db.String)

    def __init__(self, name, email, location, password, desired_feeling):
        self.name = name
        self.email = email
        self.location = location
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
         
#Online store database

class Store_Data(db.Model):
    __tablename__ = "Store_Data"
    
    Store_name = db.Column("Store Name", db.String, primary_key=True)
    Store_location = db.Column("Location", db.String)

    
        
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
    
    db.session.execute(db.select(Store_Data))
    # <-- url_for uses this function name
    return render_template('Home.html')

#User form submission handling & rendering recommendations
@app.route('/register', methods=['POST', 'GET'])
def register():
    if request.method == 'POST':
        data     = request.form 
        name     = data.get('name')
        email    = data.get('email')
        location = data.get('location')
        password = data.get('password')
        desired_feeling = data.get('desired_state')
        if name and email and location and password and desired_feeling:
            new_user = Users(name, email, location, password, desired_feeling)
            db.session.add(new_user)
            db.session.commit()
        return render_template('Home.html')
    else:
        return render_template('register.html', error="All fields required")

if __name__ == '__main__':
    app.run(debug=True)