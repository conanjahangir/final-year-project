from flask import Flask, render_template, request, redirect, session
import sqlite3, os
from datetime import timedelta
from werkzeug.security import generate_password_hash, check_password_hash

app = Flask(__name__)
app.secret_key = "secret123"
app.permanent_session_lifetime = timedelta(minutes=15)

DB = "database/db.sqlite3"

# creates / connects to the database file safely
def get_db():
    os.makedirs("database", exist_ok=True)  # ensures folder exists before DB connection
    return sqlite3.connect(DB)

# sets up all required tables if they don't already exist
def init_db():
    conn = get_db()
    cur = conn.cursor()

    # user table stores login credentials
    cur.execute("""
    CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY,
        username TEXT UNIQUE,
        email TEXT UNIQUE,
        password TEXT
    )
    """)

    # transactions table stores income and expenses
    cur.execute("""
    CREATE TABLE IF NOT EXISTS transactions (
        id INTEGER PRIMARY KEY,
        amount REAL,
        category TEXT,
        type TEXT,
        date TEXT,
        user_id INTEGER
    )
    """)

    # budget table stores user-defined budget limit
    cur.execute("""
    CREATE TABLE IF NOT EXISTS budget (
        id INTEGER PRIMARY KEY,
        total REAL,
        user_id INTEGER
    )
    """)

    conn.commit()
    conn.close()

# ================= LOGIN =================
@app.route("/", methods=["GET", "POST"])
def login():
    conn = get_db()
    cur = conn.cursor()

    if request.method == "POST":
        action = request.form["action"]  # determines if user is signing up or logging in
        username = request.form["username"]
        password = request.form["password"]

        # ===== SIGNUP FLOW =====
        if action == "signup":
            email = request.form["email"]

            # basic password strength check
            if len(password) < 6:
                return render_template("login.html", error="Password too short")

            try:
                # create new user with hashed password for security
                cur.execute(
                    "INSERT INTO users VALUES (NULL, ?, ?, ?)",
                    (username, email, generate_password_hash(password))
                )
                conn.commit()
                return render_template("login.html", success="Account created")
            except:
                # prevents duplicate usernames/emails
                return render_template("login.html", error="User exists")

        # ===== LOGIN FLOW =====
        if action == "login":
            cur.execute(
                "SELECT * FROM users WHERE username=? OR email=?",
                (username, username)
            )
            user = cur.fetchone()

            # checks password hash match
            if user and check_password_hash(user[3], password):
                session.permanent = True
                session["user_id"] = user[0]
                session["username"] = user[1]
                return redirect("/home")

            return render_template("login.html", error="Invalid login")

    return render_template("login.html")


# ================= HOME =================
@app.route("/home")
def home():
    # block access if not logged in
    if "user_id" not in session:
        return redirect("/")

    conn = get_db()
    cur = conn.cursor()

    # fetch all transactions for user (latest first)
    cur.execute("SELECT * FROM transactions WHERE user_id=? ORDER BY date DESC", (session["user_id"],))
    data = cur.fetchall()

    # calculate total income and expenses separately
    income = sum(t[1] for t in data if t[3] == "income")
    expenses = sum(t[1] for t in data if t[3] == "expense")

    # get budget if set
    cur.execute("SELECT total FROM budget WHERE user_id=?", (session["user_id"],))
    row = cur.fetchone()
    budget = row[0] if row else 0

    # calculate spending percentage
    percent = (expenses / budget * 100) if budget > 0 else 0

    # remaining balance
    remaining = income - expenses

    conn.close()

    return render_template(
        "index.html",
        username=session["username"],
        transactions=data,
        income=income,
        expenses=expenses,
        remaining=remaining,
        percent=percent,
        budget=budget
    )


# ================= ADD TRANSACTION =================
@app.route("/add", methods=["POST"])
def add():
    conn = get_db()
    cur = conn.cursor()

    # inserts a new transaction from form data
    cur.execute(
        "INSERT INTO transactions VALUES (NULL, ?, ?, ?, ?, ?)",
        (
            request.form["amount"],
            request.form["category"],
            request.form["type"],
            request.form["date"],
            session["user_id"]
        )
    )

    conn.commit()
    return redirect("/home")


# ================= BUDGET =================
@app.route("/budget", methods=["GET", "POST"])
def budget():
    if "user_id" not in session:
        return redirect("/")

    conn = get_db()
    cur = conn.cursor()

    # update budget if form submitted
    if request.method == "POST":
        cur.execute("DELETE FROM budget WHERE user_id=?", (session["user_id"],))
        cur.execute(
            "INSERT INTO budget VALUES (NULL, ?, ?)",
            (request.form["budget"], session["user_id"])
        )
        conn.commit()

    # recalculate totals for display
    cur.execute("SELECT * FROM transactions WHERE user_id=?", (session["user_id"],))
    data = cur.fetchall()

    income = sum(t[1] for t in data if t[3] == "income")
    expenses = sum(t[1] for t in data if t[3] == "expense")

    cur.execute("SELECT total FROM budget WHERE user_id=?", (session["user_id"],))
    row = cur.fetchone()
    budget_val = row[0] if row else 0

    percent = (expenses / budget_val * 100) if budget_val > 0 else 0
    over = expenses > budget_val
    remaining = income - expenses

    conn.close()

    return render_template("budget.html",
        username=session["username"],
        budget=budget_val,
        expenses=expenses,
        percent=percent,
        over=over,
        income=income,
        remaining=remaining
    )


# ================= STATISTICS =================
@app.route("/statistics", methods=["GET", "POST"])
def stats():
    if "user_id" not in session:
        return redirect("/")

    conn = get_db()
    cur = conn.cursor()
    uid = session["user_id"]

    # Get the start and end date from the form, if provided
    start_date = request.args.get('start')
    end_date = request.args.get('end')

    # Base query for expense breakdown by category
    base_query = "SELECT category, SUM(amount) FROM transactions WHERE type='expense' AND user_id=?"
    params = [uid]

    # If dates are provided, add them to the query and parameters
    if start_date and end_date:
        base_query += " AND date BETWEEN ? AND ?"
        params.extend([start_date, end_date])

    # Execute the query for expense breakdown by category
    cur.execute(base_query + " GROUP BY category", tuple(params))
    categories = cur.fetchall()

    # Query for spending over time
    timeline_query = "SELECT date, SUM(amount) FROM transactions WHERE user_id=?"
    timeline_params = [uid]

    # If dates are provided, add them to the query and parameters
    if start_date and end_date:
        timeline_query += " AND date BETWEEN ? AND ?"
        timeline_params.extend([start_date, end_date])

    cur.execute(timeline_query + " GROUP BY date ORDER BY date", tuple(timeline_params))
    timeline = cur.fetchall()

    # Monthly income vs expenses aggregation
    monthly_query = """
    SELECT strftime('%Y-%m', date),
           SUM(CASE WHEN type='income' THEN amount ELSE 0 END),
           SUM(CASE WHEN type='expense' THEN amount ELSE 0 END)
    FROM transactions
    WHERE user_id=?
    """
    monthly_params = [uid]
    if start_date and end_date:
        monthly_query += " AND date BETWEEN ? AND ?"
        monthly_params.extend([start_date, end_date])

    cur.execute(monthly_query + " GROUP BY strftime('%Y-%m', date) ORDER BY strftime('%Y-%m', date)", tuple(monthly_params))
    monthly = cur.fetchall()

    # ===== PREDICTIONS (simple trend-based guess) =====
    predictions = []
    if len(monthly) >= 2:
        last = monthly[-1]
        prev = monthly[-2]

        # naive forecasting based on difference
        pred_income = last[1] + (last[1] - prev[1])
        pred_expense = last[2] + (last[2] - prev[2])

        predictions.append(f"Next income estimate: £{round(pred_income,2)}")
        predictions.append(f"Next expenses estimate: £{round(pred_expense,2)}")

        # warning if overspending predicted
        if pred_expense > pred_income:
            predictions.append("⚠ You may overspend next month.")

    # ===== BASIC AI INSIGHTS =====
    insights = []
    total_expenses = sum(x[1] for x in categories) if categories else 0

    for cat, total in categories:
        # highlight dominant spending categories
        if total_expenses > 0 and total > total_expenses * 0.4:
            insights.append(f"{cat} dominates your spending.")

        # simple lifestyle suggestion
        if cat.lower() == "food" and total > 100:
            insights.append("Try cheaper food brands or meal prep.")

    if not insights:
        insights.append("Your spending looks balanced.")

    # ===== FINANCIAL HEALTH SCORE =====
    score = 100

    if len(monthly) >= 2:
        # penalise increasing expenses
        if monthly[-1][2] > monthly[-2][2]:
            score -= 20

    # adjust score based on total spending scale
    if total_expenses > 0:
        score -= int((total_expenses / 1000) * 10)

    score = max(score, 0)

    # run-out estimation
    runout = None

    # total income calculation
    cur.execute("SELECT SUM(amount) FROM transactions WHERE type='income' AND user_id=?", (uid,))
    income_total = cur.fetchone()[0] or 0

    # total expenses calculation
    cur.execute("SELECT SUM(amount) FROM transactions WHERE type='expense' AND user_id=?", (uid,))
    expense_total = cur.fetchone()[0] or 0

    # estimate how long money lasts based on spending rate
    if expense_total > 0:
        daily = expense_total / max(len(timeline), 1)
        if daily > 0:
            days_left = int((income_total - expense_total) / daily)
            runout = f"At current spending, funds may last ~{days_left} days."

    conn.close()

    return render_template("statistics.html",
        categories=categories,
        timeline=timeline,
        monthly=monthly,
        predictions=predictions,
        insights=insights,
        score=score,
        runout=runout
    )


# ================= LOGOUT =================
@app.route("/logout")
def logout():
    # clears session completely (logs user out)
    session.clear()
    return redirect("/")


# runs app locally in debug mode
if __name__ == "__main__":
    init_db()
    app.run(debug=True)