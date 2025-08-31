\
import os, sqlite3, io, secrets, string
from flask import Flask, render_template, request, redirect, url_for, session, send_file, flash, jsonify, make_response
from datetime import datetime, date
from zoneinfo import ZoneInfo
import qrcode
from itsdangerous import TimestampSigner, BadSignature, SignatureExpired
from PIL import Image, ImageDraw, ImageFont

# Config
APP_NAME = "La Paach"
ADMIN_USER = "lapaach"
ADMIN_PASS = "Marketingpaach2025"
SECRET_KEY = os.environ.get("SECRET_KEY", "change_this_secret_key")
BASE_URL = os.environ.get("BASE_URL", "https://la-paachentradas.onrender.com").rstrip("/")
SMTP_HOST = os.environ.get("SMTP_HOST")
SMTP_PORT = os.environ.get("SMTP_PORT")
SMTP_USER = os.environ.get("SMTP_USER")
SMTP_PASS = os.environ.get("SMTP_PASS")
EMAIL_FROM = os.environ.get("EMAIL_FROM", "La Paach <no-reply@lapaach.local>")

app = Flask(__name__)
app.secret_key = SECRET_KEY

signer = TimestampSigner(SECRET_KEY)
DB = "la_paach.db"
LIMA = ZoneInfo("America/Lima")

def get_db():
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = get_db()
    cur = conn.cursor()
    cur.execute("""CREATE TABLE IF NOT EXISTS codes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        code TEXT UNIQUE,
        created_at TEXT,
        used INTEGER DEFAULT 0,
        used_at TEXT,
        ticket_id INTEGER
    )""")
    cur.execute("""CREATE TABLE IF NOT EXISTS tickets (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        uuid TEXT UNIQUE,
        code_id INTEGER,
        first_name TEXT,
        last_name TEXT,
        dni TEXT,
        dob TEXT,
        phone TEXT,
        email TEXT,
        ticket_date TEXT,
        status TEXT DEFAULT 'NEW',
        created_at TEXT,
        used_at TEXT,
        token TEXT,
        email_sent INTEGER DEFAULT 0,
        FOREIGN KEY(code_id) REFERENCES codes(id)
    )""")
    conn.commit()
    conn.close()

init_db()

def make_code(prefix="PAACH", length=6):
    alphabet = string.ascii_uppercase + "23456789"
    body = ''.join(secrets.choice(alphabet) for _ in range(length))
    return f"{prefix}-{body}"

def sign(payload: str):
    return signer.sign(payload.encode()).decode()

def unsign(token: str):
    return signer.unsign(token).decode()

def now_lima():
    return datetime.now(LIMA)

def today_lima_str():
    return now_lima().date().isoformat()

def is_friday_sat_lima():
    return now_lima().weekday() in (4,5)

def make_branded_qr(verify_url, guest_name, ticket_date):
    qr = qrcode.QRCode(box_size=8, border=2)
    qr.add_data(verify_url)
    qr.make(fit=True)
    img_qr = qr.make_image(fill_color="black", back_color="white").convert("RGB")
    w,h = img_qr.size
    extra_h = 90
    canvas = Image.new("RGB", (w, h+extra_h), "white")
    canvas.paste(img_qr, (0,0))
    draw = ImageDraw.Draw(canvas)
    try:
        font = ImageFont.truetype("DejaVuSans-Bold.ttf", 18)
    except:
        font = ImageFont.load_default()
    draw.text((8, h+6), APP_NAME, font=font, fill="black")
    draw.text((8, h+28), guest_name, font=font, fill="black")
    draw.text((8, h+50), f"Fecha: {ticket_date}", font=font, fill="black")
    buf = io.BytesIO()
    canvas.save(buf, format="PNG")
    buf.seek(0)
    return buf.getvalue()

@app.route("/")
def index():
    return redirect(url_for("redeem"))

# Admin auth
@app.route("/admin/login", methods=["GET","POST"])
def admin_login():
    if request.method == "POST":
        u = request.form.get("username")
        p = request.form.get("password")
        if u == ADMIN_USER and p == ADMIN_PASS:
            session["admin"] = True
            return redirect(url_for("admin"))
        flash("Credenciales incorrectas", "danger")
    return render_template("admin_login.html", app_name=APP_NAME)

@app.route("/admin/logout")
def admin_logout():
    session.pop("admin", None)
    return redirect(url_for("admin_login"))

@app.route("/admin")
def admin():
    if not session.get("admin"):
        return redirect(url_for("admin_login"))
    conn = get_db()
    codes = conn.execute("SELECT * FROM codes ORDER BY id DESC LIMIT 200").fetchall()
    tickets = conn.execute("SELECT * FROM tickets ORDER BY id DESC LIMIT 200").fetchall()
    conn.close()
    return render_template("admin.html", codes=codes, tickets=tickets, app_name=APP_NAME)

@app.route("/admin/generate", methods=["POST"])
def admin_generate():
    if not session.get("admin"):
        return redirect(url_for("admin_login"))
    amount = int(request.form.get("amount", "10"))
    prefix = request.form.get("prefix", "PAACH").strip().upper() or "PAACH"
    amount = max(1, min(amount, 5000))
    conn = get_db()
    cur = conn.cursor()
    created = []
    for _ in range(amount):
        for _ in range(5):
            code = make_code(prefix=prefix, length=6)
            try:
                cur.execute("INSERT INTO codes(code, created_at) VALUES (?,?)", (code, datetime.utcnow().isoformat()))
                created.append(code)
                break
            except Exception:
                continue
    conn.commit()
    conn.close()
    flash(f"{len(created)} códigos generados", "success")
    return redirect(url_for("admin"))

@app.route("/redeem", methods=["GET","POST"])
def redeem():
    if request.method == "POST":
        data = request.form
        code = (data.get("code") or "").strip().upper()
        fn = data.get("first_name","").strip()
        ln = data.get("last_name","").strip()
        dni = data.get("dni","").strip()
        dob = data.get("dob","").strip()
        phone = data.get("phone","").strip()
        email = data.get("email","").strip()
        if not all([code, fn, ln, dni, dob, phone, email]):
            return make_response("Faltan datos", 400)
        # age check
        try:
            dob_dt = date.fromisoformat(dob)
            today = now_lima().date()
            age = today.year - dob_dt.year - ((today.month, today.day) < (dob_dt.month, dob_dt.day))
            if age < 18:
                return make_response("Debes ser mayor de 18 años", 403)
        except Exception:
            return make_response("Fecha de nacimiento inválida (YYYY-MM-DD)", 400)
        if not is_friday_sat_lima():
            return make_response("Los canjes sólo están habilitados viernes y sábados (hora Lima).", 403)
        conn = get_db()
        cur = conn.cursor()
        row = cur.execute("SELECT * FROM codes WHERE code=? AND used=0", (code,)).fetchone()
        if not row:
            conn.close()
            return make_response("Código inválido o ya usado.", 404)
        # create ticket
        tuid = secrets.token_urlsafe(12)
        ticket_date = today_lima_str()
        payload = f"{tuid}|{ticket_date}"
        token = sign(payload)
        nowiso = datetime.utcnow().isoformat()
        cur.execute("""INSERT INTO tickets(uuid, code_id, first_name, last_name, dni, dob, phone, email, ticket_date, status, created_at, token)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""", (tuid, row["id"], fn, ln, dni, dob, phone, email, ticket_date, "NEW", nowiso, token))
        ticket_id = cur.lastrowid
        cur.execute("UPDATE codes SET used=1, used_at=?, ticket_id=? WHERE id=?", (nowiso, ticket_id, row["id"]))
        conn.commit()
        conn.close()
        # generate qr
        verify_url = f"{BASE_URL}/verify?token={token}"
        guest_name = f"{fn} {ln}"
        png = make_branded_qr(verify_url, guest_name, ticket_date)
        return send_file(io.BytesIO(png), mimetype="image/png")
    return render_template("redeem.html", app_name=APP_NAME)

@app.route("/verify")
def verify():
    token = request.args.get("token")
    if not token:
        return make_response("Falta token", 400)
    try:
        payload = unsign(token)
    except SignatureExpired:
        return make_response("Token expirado", 400)
    except BadSignature:
        return make_response("Token inválido", 400)
    try:
        tuid, tdate = payload.split("|",1)
    except:
        return make_response("Payload inválido", 400)
    conn = get_db()
    t = conn.execute("SELECT * FROM tickets WHERE uuid=?", (tuid,)).fetchone()
    if not t:
        conn.close()
        return make_response("Ticket no existe", 404)
    if t["ticket_date"] != today_lima_str():
        conn.close()
        return make_response("Ticket válido solo para la fecha de emisión", 403)
    if t["status"] == "USED":
        conn.close()
        return make_response("Ticket ya usado", 409)
    conn = get_db()
    conn.execute("UPDATE tickets SET status='USED', used_at=? WHERE id=?", (datetime.utcnow().isoformat(), t["id"]))
    conn.commit()
    conn.close()
    return f"✅ Entrada válida — {t['first_name']} {t['last_name']} — DNI {t['dni']}"

if __name__ == "__main__":
    app.run("0.0.0.0", 5000, debug=True)
