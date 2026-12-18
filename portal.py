from datetime import date, timedelta
import io
from pathlib import Path
import re
import secrets
import sqlite3

import click
from flask import (Flask, abort, current_app, flash, g, redirect, render_template,
                   request, send_file, session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename


def db():
    if "db" not in g:
        g.db = sqlite3.connect(current_app.config["DATABASE"])
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys=ON")
    return g.db


def add_user(username, password, agency=False):
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,47}", username):
        raise ValueError("Use 1–48 lowercase letters, numbers or hyphens for the account name.")
    if len(password) < 12:
        raise ValueError("Use at least 12 characters for the password.")
    with db() as conn:
        conn.execute("INSERT INTO users VALUES (?,?,?)",
                     (username, generate_password_hash(password), agency))


def create_app(home=None):
    app = Flask(__name__)
    root = Path(home or app.instance_path)
    root.mkdir(parents=True, exist_ok=True)
    app.config.update(DATABASE=root / "portal.sqlite3", MAX_CONTENT_LENGTH=9 * 1024**2,
                      SESSION_COOKIE_SAMESITE="Lax", PERMANENT_SESSION_LIFETIME=timedelta(hours=8))

    @app.teardown_appcontext
    def close_db(error):
        if conn := g.pop("db", None):
            conn.close()

    with app.app_context(), db() as conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS config (id INTEGER PRIMARY KEY, secret TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS users (name TEXT PRIMARY KEY, hash TEXT NOT NULL, agency INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS projects (
                owner TEXT PRIMARY KEY REFERENCES users(name), title TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS posts (
                id INTEGER PRIMARY KEY, owner TEXT NOT NULL REFERENCES users(name), kind TEXT NOT NULL,
                title TEXT NOT NULL, detail TEXT NOT NULL, due TEXT, filename TEXT, payload BLOB,
                created TEXT NOT NULL DEFAULT CURRENT_DATE);
        """)
        conn.execute("INSERT OR IGNORE INTO config VALUES (1,?)", (secrets.token_hex(32),))
        app.secret_key = conn.execute("SELECT secret FROM config WHERE id=1").fetchone()[0]

    @app.cli.command("add-user")
    @click.argument("name")
    @click.option("--agency", is_flag=True, help="Allow publishing to all client workspaces.")
    @click.password_option()
    def provision(name, agency, password):
        try:
            add_user(name, password, agency)
        except (ValueError, sqlite3.IntegrityError) as exc:
            raise click.ClickException(str(exc)) from exc
        click.echo(f"Created {name}.")

    @app.template_filter("display_date")
    def display_date(value, fmt="%b %d, %Y"):
        return date.fromisoformat(value).strftime(fmt)

    @app.before_request
    def authorize():
        if request.endpoint == "static":
            return
        g.user = db().execute("SELECT name,agency FROM users WHERE name=?",
                              (session.get("user"),)).fetchone()
        if not g.user and request.endpoint != "login":
            return redirect(url_for("login"))
        if "csrf" not in session:
            session["csrf"] = secrets.token_hex(24)
        if request.method == "POST" and request.form.get("csrf") != session["csrf"]:
            abort(403, "Reload the page and try again.")

    @app.after_request
    def headers(response):
        response.headers.update({"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; form-action 'self'"})
        return response

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if request.method == "POST":
            name = request.form.get("username", "").strip().lower()
            row = db().execute("SELECT hash FROM users WHERE name=?", (name,)).fetchone()
            if not row or not check_password_hash(row["hash"], request.form.get("password", "")):
                return render_template("login.html", error="Account name or password is incorrect."), 401
            session.clear()
            session.update(user=name, csrf=secrets.token_hex(24))
            session.permanent = True
            return redirect(url_for("index"))
        return render_template("login.html")

    @app.post("/logout")
    def logout():
        session.clear()
        return redirect(url_for("login"))

    @app.get("/")
    def index():
        if not g.user["agency"]:
            return redirect(url_for("workspace", name=g.user["name"]))
        clients = db().execute("""
            SELECT name, projects.title AS project, posts.title, created FROM users
            LEFT JOIN projects ON projects.owner=users.name
            LEFT JOIN posts ON posts.id=(
                SELECT max(id) FROM posts WHERE owner=users.name AND kind='update'
            ) WHERE agency=0 ORDER BY created DESC, name
        """).fetchall()
        return render_template("clients.html", clients=clients)

    @app.post("/workspace/<name>/name")
    def rename_project(name):
        if not g.user["agency"]:
            abort(403)
        title = request.form.get("title", "").strip()
        if not 1 <= len(title) <= 120:
            abort(400, "Enter a project name of 1–120 characters.")
        with db() as conn:
            saved = conn.execute("""INSERT INTO projects(owner,title)
                SELECT name, ? FROM users WHERE name=? AND agency=0
                ON CONFLICT(owner) DO UPDATE SET title=excluded.title""", (title, name))
            if not saved.rowcount:
                abort(404)
        return redirect(url_for("workspace", name=name))

    @app.route("/workspace/<name>", methods=["GET", "POST"])
    def workspace(name):
        if not g.user["agency"] and g.user["name"] != name:
            abort(404)
        client = db().execute("""SELECT title FROM users LEFT JOIN projects ON owner=name
            WHERE name=? AND agency=0""", (name,)).fetchone()
        if not client:
            abort(404)
        if request.method == "POST":
            if not g.user["agency"]:
                abort(403)
            form = request.form
            kind, title, detail = (form.get(k, "").strip() for k in ("kind", "title", "detail"))
            if kind not in ("milestone", "file", "update") or not 1 <= len(title) <= 120 or len(detail) > 4000:
                abort(400, "Choose a publication type, enter a title, and keep notes under 4,001 characters.")
            filename = payload = due = None
            if kind == "milestone":
                try:
                    due = date.fromisoformat(form.get("due", "")).isoformat()
                except ValueError:
                    abort(400, "Choose a valid milestone date.")
            if kind == "file":
                upload = request.files.get("upload")
                if not upload or not (filename := secure_filename(upload.filename)):
                    abort(400, "Select a file with a valid filename.")
                payload = upload.read()
                if not payload or len(payload) > 8 * 1024**2:
                    abort(400, "Choose a nonempty file of 8 MiB or less.")
            with db() as conn:
                conn.execute("""INSERT INTO posts(owner,kind,title,detail,due,filename,payload)
                    VALUES (?,?,?,?,?,?,?)""", (name, kind, title, detail, due, filename, payload))
            flash(f"Published to {name}.")
            return redirect(url_for("workspace", name=name))
        posts = db().execute("""SELECT id,kind,title,detail,due,filename,created FROM posts
            WHERE owner=? ORDER BY due ASC, id DESC""", (name,)).fetchall()
        return render_template("workspace.html", name=name, project=client["title"], posts=posts)

    @app.get("/download/<int:item>")
    def download(item):
        row = db().execute("""SELECT filename,payload FROM posts WHERE id=? AND kind='file'
            AND (owner=? OR ?=1)""", (item, g.user["name"], g.user["agency"])).fetchone()
        if not row:
            abort(404)
        return send_file(io.BytesIO(row["payload"]), mimetype="application/octet-stream",
                         as_attachment=True, download_name=row["filename"])

    return app
