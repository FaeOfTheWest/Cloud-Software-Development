import os
import re
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from urllib.parse import urlencode

import psycopg2
from authlib.integrations.base_client.errors import OAuthError
from authlib.integrations.flask_client import OAuth
from dotenv import load_dotenv
from flask import Flask, jsonify, redirect, request, session
from psycopg2 import errors, pool
from psycopg2.extras import RealDictCursor
from werkzeug.exceptions import HTTPException
from werkzeug.middleware.proxy_fix import ProxyFix

load_dotenv()
load_dotenv()

DEV = os.getenv("FLASK_ENV") == "dev"

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024  # reject huge bodies (413)
AUTH_DISABLED = DEV and os.getenv("AUTH_DISABLED") == "1"  # local dev only

APP_URL = os.environ["APP_URL"].rstrip("/")


app.secret_key = os.environ["SECRET_KEY"]
app.config.update(
    SESSION_COOKIE_SECURE=not DEV,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
)
# nginx sets X-Forwarded-Proto=https
app.wsgi_app = ProxyFix(app.wsgi_app, x_proto=1)

oauth = OAuth(app)
oauth.register(
    name="cognito",
    client_id=os.environ["COGNITO_CLIENT_ID"],
    client_secret=os.environ["COGNITO_CLIENT_SECRET"],
    server_metadata_url=os.environ["COGNITO_METADATA_URL"],
    client_kwargs={"scope": "openid email profile"},
)

if DEV:
    # Only needed when the frontend runs on a different local port.
    # In production CloudFront serves both, so same-origin and no CORS.
    from flask_cors import CORS

    CORS(app)

db_kwargs = dict(
    host=os.environ["DB_HOST"],
    port=os.getenv("DB_PORT", "5432"),
    dbname=os.getenv("DB_NAME", "library"),
    user=os.environ["DB_USER"],
    password=os.environ["DB_PASSWORD"],
    sslmode=os.getenv("DB_SSLMODE", "verify-full"),
    # Detect dead connections (idle timeouts, RDS failover)
    keepalives=1,
    keepalives_idle=30,
    keepalives_interval=10,
    keepalives_count=3,
)
if os.getenv("DB_SSLROOTCERT"):
    db_kwargs["sslrootcert"] = os.environ["DB_SSLROOTCERT"]

db_pool = pool.ThreadedConnectionPool(1, 5, **db_kwargs)


@contextmanager
def get_cursor():
    """Yield a dict cursor; commit on success, rollback on error."""
    conn = db_pool.getconn()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            yield cur
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        db_pool.putconn(conn)


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def error(message, status):
    return jsonify({"success": False, "message": message,
                    "timestamp": now()}), status

PUBLIC_ENDPOINTS = {"health", "login", "callback", "logout", "me"}


@app.before_request
def require_login():
    if AUTH_DISABLED or request.method == "OPTIONS":
        return None
    if request.endpoint in PUBLIC_ENDPOINTS:
        return None
    if "admin_id" not in session:
        return error("Login required", 401)
    return None


@app.route("/login")
def login():
    # Built from APP_URL, not url_for(), because CloudFront terminates HTTPS
    return oauth.cognito.authorize_redirect(f"{APP_URL}/callback")


@app.route("/callback")
def callback():
    try:
        token = oauth.cognito.authorize_access_token()  # validates id_token
    except OAuthError:
        session.clear()
        return error("Login failed. Please try again.", 400)

    claims = token.get("userinfo") or {}
    sub = claims.get("sub")
    email = (claims.get("email") or "").strip().lower()
    if not sub or not email or claims.get("email_verified") not in (True, "true"):
        session.clear()
        return error("A verified email is required", 403)

    with get_cursor() as cur:
        cur.execute(
            "SELECT id, username FROM admin_access WHERE oidc_sub = %s", (sub,)
        )
        admin = cur.fetchone()
        if not admin:
            # First login: claim the pre-seeded row (atomic, only if unclaimed)
            cur.execute(
                """UPDATE admin_access SET oidc_sub = %s
                   WHERE lower(email) = %s AND oidc_sub IS NULL
                   RETURNING id, username""",
                (sub, email),
            )
            admin = cur.fetchone()

    session.clear()
    if not admin:
        return error("This account is not an authorized admin", 403)

    session["admin_id"] = admin["id"]
    session["name"] = admin["username"]
    session.permanent = True
    return redirect("/")


@app.route("/api/me")
def me():
    if AUTH_DISABLED:
        return jsonify({"authenticated": True, "name": "Dev"})
    if "admin_id" not in session:
        return jsonify({"authenticated": False})
    return jsonify({"authenticated": True, "name": session["name"]})


@app.route("/logout")
def logout():
    session.clear()
    query = urlencode({
        "client_id": os.environ["COGNITO_CLIENT_ID"],
        "logout_uri": f"{APP_URL}/",
    })
    return redirect(f"{os.environ['COGNITO_DOMAIN'].rstrip('/')}/logout?{query}")

# ---------------------------------------------------------------- validation

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MAX_INT = 2**31 - 1  # Postgres INT


class ValidationError(Exception):
    pass


def json_body():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise ValidationError("Request body must be a JSON object")
    return data


def clean_str(data, key, max_len):
    v = data.get(key)
    if not isinstance(v, str):
        raise ValidationError(f"{key} must be a string")
    v = v.strip()
    if not v:
        raise ValidationError(f"{key} is required")
    if len(v) > max_len:
        raise ValidationError(f"{key} must be at most {max_len} characters")
    return v


def check_id(v, key):
    if isinstance(v, bool) or not isinstance(v, int) or not 0 < v <= MAX_INT:
        raise ValidationError(f"{key} must be a positive integer")
    return v


def clean_id(data, key):
    return check_id(data.get(key), key)


def clean_due_date(data, key):
    v = data.get(key)
    try:
        d = date.fromisoformat(v)
    except (TypeError, ValueError):
        raise ValidationError(f"{key} must be a date (YYYY-MM-DD)")
    if d < date.today():
        raise ValidationError(f"{key} cannot be in the past")
    return d


@app.errorhandler(ValidationError)
def on_validation_error(e):
    return error(str(e), 400)


@app.errorhandler(Exception)
def on_unexpected_error(e):
    if isinstance(e, HTTPException):
        return error(e.description, e.code)
    app.logger.exception("Unhandled error")  # details go to logs only
    return error("Internal server error", 500)


# ------------------------------------------------------------------- queries

# Books joined with their active loan (if any), shaped like the old API
BOOK_SELECT = """
    SELECT b.id,
           b.title   AS "bookTitle",
           b.author,
           l.user_id AS "currentHolder",
           to_char(l.borrowed_on, 'YYYY-MM-DD') AS "borrowDate",
           to_char(l.due_on,      'YYYY-MM-DD') AS "dueDate"
    FROM books b
    LEFT JOIN loans l
           ON l.book_id = b.id AND l.returned_on IS NULL
"""


def fetch_book(cur, book_id):
    cur.execute(BOOK_SELECT + " WHERE b.id = %s", (book_id,))
    return cur.fetchone()


# -------------------------------------------------------------------- routes


@app.route("/api/users", methods=["GET"])
def get_users():
    with get_cursor() as cur:
        cur.execute("SELECT id, name, email FROM users ORDER BY id")
        users = cur.fetchall()
    return jsonify({"success": True, "data": users, "timestamp": now()})


@app.route("/api/books", methods=["GET"])
def get_books():
    with get_cursor() as cur:
        cur.execute(BOOK_SELECT + " ORDER BY b.id")
        books = cur.fetchall()
    return jsonify({"success": True, "data": books, "timestamp": now()})


@app.route("/api/books/available", methods=["GET"])
def get_available_books():
    """Books with no active loan"""
    with get_cursor() as cur:
        cur.execute(BOOK_SELECT + " WHERE l.id IS NULL ORDER BY b.id")
        books = cur.fetchall()
    return jsonify({"success": True, "data": books, "timestamp": now()})


@app.route("/api/users/<int:user_id>/books", methods=["GET"])
def get_user_books(user_id):
    """Books currently borrowed by a specific user"""
    check_id(user_id, "userId")
    with get_cursor() as cur:
        cur.execute("SELECT id, name FROM users WHERE id = %s", (user_id,))
        user = cur.fetchone()
        if not user:
            return error("User not found", 404)

        cur.execute(
            BOOK_SELECT + " WHERE l.user_id = %s ORDER BY b.id", (user_id,)
        )
        books = cur.fetchall()

    return jsonify({
        "success": True,
        "userName": user["name"],
        "data": books,
        "timestamp": now(),
    })


@app.route("/api/users", methods=["POST"])
def add_user():
    data = json_body()
    name = clean_str(data, "name", 100)
    email = clean_str(data, "email", 254).lower()
    if not EMAIL_RE.match(email):
        raise ValidationError("Invalid email address")

    try:
        with get_cursor() as cur:
            cur.execute(
                """INSERT INTO users (name, email) VALUES (%s, %s)
                   RETURNING id, name, email""",
                (name, email),
            )
            new_user = cur.fetchone()
    except errors.UniqueViolation:
        return error("A user with that email already exists", 409)

    return jsonify({
        "success": True,
        "data": new_user,
        "message": "User added",
        "timestamp": now(),
    }), 201


@app.route("/api/books/add", methods=["POST"])
def add_book_to_library():
    """Add a new book to the library"""
    data = json_body()
    title = clean_str(data, "bookTitle", 200)
    author = clean_str(data, "author", 100)

    with get_cursor() as cur:
        cur.execute(
            "INSERT INTO books (title, author) VALUES (%s, %s) RETURNING id",
            (title, author),
        )
        new_book = fetch_book(cur, cur.fetchone()["id"])

    return jsonify({
        "success": True,
        "data": new_book,
        "message": "Book added to library",
        "timestamp": now(),
    }), 201


@app.route("/api/books/borrow", methods=["POST"])
def borrow_book():
    """Create a loan for a book"""
    data = json_body()
    book_id = clean_id(data, "bookId")
    user_id = clean_id(data, "userId")
    due_date = clean_due_date(data, "dueDate")

    try:
        with get_cursor() as cur:
            book = fetch_book(cur, book_id)
            if not book:
                return error("Book not found", 404)

            if book["currentHolder"] is not None:
                cur.execute("SELECT name FROM users WHERE id = %s",
                            (book["currentHolder"],))
                holder = cur.fetchone()
                name = holder["name"] if holder else "Unknown"
                return error(f"Book already borrowed by {name}", 400)

            cur.execute("SELECT id, name FROM users WHERE id = %s",
                        (user_id,))
            user = cur.fetchone()
            if not user:
                return error("User not found", 404)

            cur.execute(
                "INSERT INTO loans (book_id, user_id, due_on) "
                "VALUES (%s, %s, %s)",
                (book_id, user_id, due_date),
            )
            book = fetch_book(cur, book_id)

    except errors.UniqueViolation:
        # Someone else borrowed it between our check and insert
        return error("Book was just borrowed by someone else", 409)
    except errors.CheckViolation:
        # Backstop for DB/app timezone edge cases
        return error("dueDate cannot be before the borrow date", 400)

    return jsonify({
        "success": True,
        "data": book,
        "message": f'{user["name"]} borrowed {book["bookTitle"]}',
        "timestamp": now(),
    }), 201


@app.route("/api/books/return", methods=["POST"])
def return_book():
    """Close the active loan for a book"""
    data = json_body()
    book_id = clean_id(data, "bookId")

    with get_cursor() as cur:
        if not fetch_book(cur, book_id):
            return error("Book not found", 404)

        cur.execute(
            """UPDATE loans SET returned_on = CURRENT_DATE
               WHERE book_id = %s AND returned_on IS NULL
               RETURNING user_id""",
            (book_id,),
        )
        loan = cur.fetchone()
        if not loan:
            return error("This book is not currently borrowed", 400)

        cur.execute("SELECT name FROM users WHERE id = %s",
                    (loan["user_id"],))
        user = cur.fetchone()
        user_name = user["name"] if user else "Unknown"
        book = fetch_book(cur, book_id)

    return jsonify({
        "success": True,
        "data": book,
        "message": f'{user_name} returned {book["bookTitle"]}',
        "timestamp": now(),
    }), 200


@app.route("/health", methods=["GET"])
def health():
    try:
        with get_cursor() as cur:
            cur.execute("SELECT 1")
        status, code = "healthy", 200
    except psycopg2.Error:
        status, code = "database unavailable", 503
    return jsonify({"status": status, "timestamp": now()}), code


if __name__ == "__main__":
    # Local development only. Production uses gunicorn.
    app.run(debug=DEV, host="127.0.0.1", port=int(os.getenv("PORT", 5000)))