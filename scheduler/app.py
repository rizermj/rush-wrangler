from flask import Flask, render_template, request, send_file
from main import main

app = Flask(__name__)

@app.route("/")
def home():
    return render_template("index.html")

@app.route("/generate", methods =["POST"])
def generate():
    recruiter_files = request.files["recruiters"]
    openHouse_availabilty_files = request.files["oh_availability"]
    phil_availabilty_files = request.files["phil_availability"]
    sis_availabilty_files = request.files["sis_availability"]
    preferences_files = request.files["preferences"]
    separtaion_files = request.files["separations"]
    round_info_file = request.files["round_info"]

    output = main(round_info_file, recruiter_files, preferences_files,separtaion_files,openHouse_availabilty_files,phil_availabilty_files, sis_availabilty_files)

    return send_file(
        output,
        as_attachment = True,
        download_name = "schedule.xlsx"

    )



if __name__ == "__main__":
    app.run(debug=True)