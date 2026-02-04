from flask import Flask, render_template, request, redirect, url_for, session
from flask_socketio import SocketIO, emit
import mysql.connector
import random, string
import qrcode 
import io
import base64,webbrowser
from generate_qr import generate_qr_base64
from pyngrok import ngrok

app = Flask(__name__)
app.secret_key = "secret123"
socketio = SocketIO(app, cors_allowed_origins="*")

# ---------------- Database ----------------
db = mysql.connector.connect(
    host="localhost",
    user="root",
    password="root",
    database="quiz__db"
)
cursor = db.cursor(dictionary=True)

# ---------------- Global Memory ----------------
students = {}
players = {}   # admin dashboard live players


# ======================================================
# ================= ADMIN STATS =========================
def get_admin_stats():
    category_map = {}

    for sid, p in players.items():
        cat = p["category"]

        if cat not in category_map:
            category_map[cat] = []

        category_map[cat].append({
            "name": p["name"],
            "score": p["score"],
            "age_group": p["age_group"],
            "status": p["status"]     # ✅ STATUS ADDED
        })

    for cat in category_map:
        category_map[cat].sort(key=lambda x: x["score"], reverse=True)

    return {
        "total_players": len(players),
        "categories": category_map
    }


# ======================================================
# ================= ROUTES ==============================
@app.route("/")
def index():
    return render_template("welcome.html")

@app.route("/qr")
def qr_home():
    # SAME NETWORK ku
    public_url=ngrok.connect(5000).public_url
    join_url = f"{public_url}/join"

    qr_code = generate_qr_base64(join_url)

    return render_template(
        "qr_home.html",
        qr_code=qr_code
    )    


@app.route("/admin", methods=["GET", "POST"])
def admin_login():
    if request.method == "POST":
        if request.form.get("username") == "admin" and request.form.get("password") == "admin123":
            session["admin_logged_in"] = True
            return redirect(url_for("admin_home"))
        return render_template("admin_login.html", error="Invalid login")
    return render_template("admin_login.html")


@app.route("/admin/home")
def admin_home():
    if not session.get("admin_logged_in"):
        return redirect(url_for("admin_login"))
    return render_template("admin_home.html")


@app.route("/admin/dashboard")
def admin_dashboard():
    if not session.get("admin_logged_in"):
        return redirect(url_for("admin_login"))
    return render_template("admin_dashboard.html")

@app.route("/admin/add-question", methods=["GET", "POST"])
def add_question():
    if not session.get("admin_logged_in"):
        return redirect(url_for("admin_login"))

    cursor.execute("SELECT * FROM categories")
    categories = cursor.fetchall()

    if request.method == "POST":
        category_name = request.form.get("category")
        age_group = request.form.get("age_group")
        question = request.form.get("question")
        option1 = request.form.get("option1")
        option2 = request.form.get("option2")
        option3 = request.form.get("option3")
        option4 = request.form.get("option4")
        correct = request.form.get("correct")

        if not all([category_name, age_group, question, option1, option2, option3, option4, correct]):
            return render_template("add_question.html",
                                   categories=categories,
                                   error="All fields are required")

        cursor.execute("SELECT id FROM categories WHERE name=%s", (category_name,))
        cat = cursor.fetchone()
        if not cat:
            return render_template("add_question.html",
                                   categories=categories,
                                   error="Invalid category")

        category_id = cat["id"]

        # Duplicate exact question check
        cursor.execute("""
            SELECT id FROM questions
            WHERE TRIM(LOWER(question_text)) = TRIM(LOWER(%s))
        """, (question,))
        if cursor.fetchone():
            return render_template("add_question.html",
                                   categories=categories,
                                   error="⚠ Question already exists")

        cursor.execute("""
            INSERT INTO questions
            (category_id, question_text, option1, option2, option3, option4, correct_option, age_group)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
        """, (category_id, question, option1, option2, option3, option4, correct, age_group))
        db.commit()

        return render_template("add_question.html",
                               categories=categories,
                               success="Question added successfully ✅")

    return render_template("add_question.html", categories=categories)    


@app.route("/admin/logout")
def admin_logout():
    session.pop("admin_logged_in", None)
    return redirect(url_for("admin_login"))


# ======================================================
# ================= STUDENT JOIN ========================
@app.route("/join", methods=["GET", "POST"])
def join():
    cursor.execute("SELECT * FROM categories")
    categories = cursor.fetchall()

    if request.method == "POST":
        name = request.form.get("name")
        category_name, age_group = request.form.get("category_age").split("|")

        cursor.execute("SELECT id FROM categories WHERE name=%s", (category_name,))
        cat = cursor.fetchone()

        cursor.execute("""
            SELECT * FROM questions
            WHERE category_id=%s AND age_group=%s
        """, (cat["id"], age_group))
        questions = cursor.fetchall()

        sid = ''.join(random.choices(string.ascii_letters + string.digits, k=6))
        session["sid"] = sid

        students[sid] = {
            "name": name,
            "category": category_name,
            "age_group": age_group,
            "score": 0,
            "current_question": 0,
            "questions": questions
        }

        return redirect(url_for("quiz"))

    return render_template("join.html", categories=categories)


@app.route("/quiz")
def quiz():
    if "sid" not in session or session["sid"] not in students:
        return redirect(url_for("join"))
    return render_template("quiz.html")


# ======================================================
# ================= SOCKET EVENTS =======================
@socketio.on("join_quiz")
def join_quiz():
    sid = session.get("sid")
    student = students.get(sid)
    if not student:
        return

    players[sid] = {
        "name": student["name"],
        "category": student["category"],
        "age_group": student["age_group"],
        "score": 0,
        "status": "Playing"   # ✅
    }

    emit("update_admin", get_admin_stats(), broadcast=True)

    random.shuffle(student["questions"])
    q = student["questions"][0]

    emit("new_question", {
        "qno": 1,
        "question": q["question_text"],
        "options": random.sample(
            [q["option1"], q["option2"], q["option3"], q["option4"]], 4),
        "time": 10,
        "score": 0
    })


@socketio.on("submit_answer")
def submit_answer(data):
    sid = session.get("sid")
    student = students.get(sid)
    if not student:
        return

    q = student["questions"][student["current_question"]]
    selected = data.get("answer")
    time_left = data.get("time_left", 0)

    if selected == q["correct_option"]:
        student["score"] += round(10 * (time_left / 10))

    players[sid]["score"] = student["score"]
    emit("update_admin", get_admin_stats(), broadcast=True)

    emit("answer_result", {
        "correct": q["correct_option"],
        "selected": selected,
        "score": student["score"]
    })

    socketio.sleep(1.5)

    student["current_question"] += 1
    idx = student["current_question"]

    # ================= QUIZ FINISHED =================
    if idx >= len(student["questions"]):

        players[sid]["status"] = "Finished"   # ✅ STATUS UPDATE
        emit("update_admin", get_admin_stats(), broadcast=True)

        emit("quiz_finished", {"final_score": student["score"]})

        # remove after 5 seconds (non-blocking)
        def remove_later(sid):
            socketio.sleep(5)
            players.pop(sid, None)
            socketio.emit("update_admin", get_admin_stats(), broadcast=True)

        socketio.start_background_task(remove_later, sid)
        return

    q = student["questions"][idx]

    emit("new_question", {
        "qno": idx + 1,
        "question": q["question_text"],
        "options": random.sample(
            [q["option1"], q["option2"], q["option3"], q["option4"]], 4),
        "time": 10,
        "score": student["score"]
    })


@socketio.on("disconnect")
def disconnect():
    sid = session.get("sid")
    if sid in players:
        players.pop(sid, None)
        emit("update_admin", get_admin_stats(), broadcast=True)


if __name__ == "__main__":

    webbrowser.open("http://127.0.0.1:5000/qr")  
    socketio.run(app,host="0.0.0.0",port=5000, debug=False)