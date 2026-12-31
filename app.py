import os
import json
import secrets
import sqlite3
from datetime import datetime
from functools import wraps
from pathlib import Path

from flask import Flask, abort, flash, g, redirect, render_template, request, session, url_for

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = Path(os.environ.get("COCKTAIL_DB", BASE_DIR / "cocktail_party.db"))
MENU_FILE = BASE_DIR / "menu.json"
app = Flask(__name__)
app.secret_key = "a89944d0fda639df22ba83332279a7cf5545d1aa658139d3bf27e3aff923af27"
app.config["PARTY_CODE"] = "guest"
app.config["HOST_CODE"] = "host"

MENU_FIELDS = ("id", "name", "ingredients", "description", "style", "image", "glassware", "glassware_image", "category")
ORDER_CONFIRMATION_MESSAGES = (
    "Lovely choice,", "Excellent pick,", "Great taste,", "Nice one,", "Good call,",
    "That sounds delicious,", "Smooth choice,", "Well chosen,", "Your taste is showing,",
    "You picked a good one,", "Tonight just got better,", "That’s a bar favorite,",
    "Ready for a good sip,", "One excellent drink coming up,", "Wonderful pick,",
    "Couldn’t go wrong with that,", "That’s a crowd pleaser,", "Fantastic choice,",
    "Treat yourself,", "Here’s to good taste,", "Lovely pick,", "Cheers to you,",
    "Something special is on its way,", "A little moment of joy,", "Good things are pouring,",
    "Well played,", "Your evening’s looking up,", "That one’s worth the wait,",
    "Something lovely is coming,", "You know what you like,"
)


def load_menu():
    try:
        menu_data = json.loads(MENU_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Could not read {MENU_FILE.name}: {exc}") from exc
    if not isinstance(menu_data, list) or not menu_data:
        raise RuntimeError(f"{MENU_FILE.name} must contain a non-empty JSON list of drinks.")
    menu = []
    seen_ids = set()
    for index, drink in enumerate(menu_data, start=1):
        if not isinstance(drink, dict) or any(not isinstance(drink.get(key), str) or not drink[key].strip() for key in MENU_FIELDS):
            raise RuntimeError(f"Drink #{index} in {MENU_FILE.name} needs non-empty text fields: {', '.join(MENU_FIELDS)}.")
        if not isinstance(drink.get("vegan_option"), bool):
            raise RuntimeError(f"Drink #{index} in {MENU_FILE.name} needs a true/false vegan_option field.")
        if drink["category"].strip() not in {"Alcoholic", "Non-Alcoholic"}:
            raise RuntimeError(f"Drink #{index} in {MENU_FILE.name} needs category 'Alcoholic' or 'Non-Alcoholic'.")
        drink_id = drink["id"].strip()
        if drink_id in seen_ids:
            raise RuntimeError(f"Duplicate drink id '{drink_id}' in {MENU_FILE.name}.")
        seen_ids.add(drink_id)
        menu.append(
            tuple(drink[key].strip() for key in MENU_FIELDS[:5])
            + ("", int(drink["vegan_option"]), index - 1, drink["glassware"].strip(),
               drink["glassware_image"].strip(), drink["image"].strip(), drink["category"].strip(),
               drink.get("abv"))
        )
    return menu


def load_recipes():
    recipes_file = BASE_DIR / "recipes.json"
    try:
        data = json.loads(recipes_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Could not read {recipes_file.name}: {exc}") from exc
    if not isinstance(data, dict):
        raise RuntimeError(f"{recipes_file.name} must contain a JSON object keyed by drink id.")
    return data


def group_menu_sections(cocktails):
    categories = ("Alcoholic", "Non-Alcoholic")
    return [
        (category, [drink for drink in cocktails if drink["category"] == category])
        for category in categories
        if any(drink["category"] == category for drink in cocktails)
    ]


def get_db():
    if "db" not in g:
        DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


@app.teardown_appcontext
def close_db(_error=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db():
    menu = load_menu()
    db = get_db()
    db.executescript("""
        CREATE TABLE IF NOT EXISTS events (
            id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
            created_at TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'Archived'
        );
        CREATE TABLE IF NOT EXISTS rounds (
            id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'Open', created_at TEXT NOT NULL,
            closed_at TEXT, event_id INTEGER REFERENCES events(id)
        );
        CREATE TABLE IF NOT EXISTS cocktails (
            id TEXT PRIMARY KEY, name TEXT NOT NULL, ingredients TEXT NOT NULL,
            description TEXT NOT NULL, style TEXT NOT NULL, emoji TEXT NOT NULL,
            available INTEGER NOT NULL DEFAULT 1, vegan_option INTEGER NOT NULL DEFAULT 0,
            position INTEGER NOT NULL DEFAULT 0, glassware TEXT NOT NULL DEFAULT '',
            glassware_image TEXT NOT NULL DEFAULT '', image TEXT NOT NULL DEFAULT '',
            category TEXT NOT NULL DEFAULT 'Alcoholic', alcohol_percent REAL
        );
        CREATE TABLE IF NOT EXISTS orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT, guest TEXT NOT NULL,
            note TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'New',
            created_at TEXT NOT NULL, event_id INTEGER REFERENCES events(id)
        );
        CREATE TABLE IF NOT EXISTS order_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT, order_id INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
            cocktail_id TEXT NOT NULL, cocktail_name TEXT NOT NULL, quantity INTEGER NOT NULL CHECK(quantity > 0),
            vegan_option INTEGER NOT NULL DEFAULT 0
        );
    """)
    round_columns = {row[1] for row in db.execute("PRAGMA table_info(rounds)")}
    if "event_id" not in round_columns:
        db.execute("ALTER TABLE rounds ADD COLUMN event_id INTEGER REFERENCES events(id)")
    order_columns = {row[1] for row in db.execute("PRAGMA table_info(orders)")}
    if "round_id" not in order_columns:
        db.execute("ALTER TABLE orders ADD COLUMN round_id INTEGER REFERENCES rounds(id)")
    if "guest_key" not in order_columns:
        db.execute("ALTER TABLE orders ADD COLUMN guest_key TEXT")
    if "event_id" not in order_columns:
        db.execute("ALTER TABLE orders ADD COLUMN event_id INTEGER REFERENCES events(id)")
    cocktail_columns = {row[1] for row in db.execute("PRAGMA table_info(cocktails)")}
    if "vegan_option" not in cocktail_columns:
        db.execute("ALTER TABLE cocktails ADD COLUMN vegan_option INTEGER NOT NULL DEFAULT 0")
    if "position" not in cocktail_columns:
        db.execute("ALTER TABLE cocktails ADD COLUMN position INTEGER NOT NULL DEFAULT 0")
    if "glassware" not in cocktail_columns:
        db.execute("ALTER TABLE cocktails ADD COLUMN glassware TEXT NOT NULL DEFAULT ''")
    if "glassware_image" not in cocktail_columns:
        db.execute("ALTER TABLE cocktails ADD COLUMN glassware_image TEXT NOT NULL DEFAULT ''")
    if "image" not in cocktail_columns:
        db.execute("ALTER TABLE cocktails ADD COLUMN image TEXT NOT NULL DEFAULT ''")
    if "category" not in cocktail_columns:
        db.execute("ALTER TABLE cocktails ADD COLUMN category TEXT NOT NULL DEFAULT 'Alcoholic'")
    if "alcohol_percent" not in cocktail_columns:
        db.execute("ALTER TABLE cocktails ADD COLUMN alcohol_percent REAL")
    item_columns = {row[1] for row in db.execute("PRAGMA table_info(order_items)")}
    if "vegan_option" not in item_columns:
        db.execute("ALTER TABLE order_items ADD COLUMN vegan_option INTEGER NOT NULL DEFAULT 0")
    db.execute("CREATE UNIQUE INDEX IF NOT EXISTS one_order_per_guest_round ON orders(round_id, guest_key)")
    active_event = db.execute("SELECT id FROM events WHERE status='Active' ORDER BY id DESC LIMIT 1").fetchone()
    if not active_event:
        db.execute("UPDATE events SET status='Archived' WHERE status='Active'")
        cur = db.execute("INSERT INTO events(name,created_at,status) VALUES(?,?, 'Active')", ("Current event", datetime.now().strftime("%Y-%m-%d %H:%M")))
        active_event_id = cur.lastrowid
    else:
        active_event_id = active_event["id"]
        db.execute("UPDATE events SET status='Archived' WHERE status='Active' AND id<>?", (active_event_id,))
    db.execute("UPDATE rounds SET event_id=? WHERE event_id IS NULL", (active_event_id,))
    db.execute("UPDATE orders SET event_id=? WHERE event_id IS NULL", (active_event_id,))
    menu_ids = [drink[0] for drink in menu]
    if menu_ids:
        placeholders = ",".join("?" for _ in menu_ids)
        db.execute(f"DELETE FROM cocktails WHERE id NOT IN ({placeholders})", menu_ids)
    else:
        db.execute("DELETE FROM cocktails")
    db.executemany("""
        INSERT INTO cocktails(id,name,ingredients,description,style,emoji,vegan_option,position,glassware,glassware_image,image,category,alcohol_percent) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(id) DO UPDATE SET name=excluded.name, ingredients=excluded.ingredients,
          description=excluded.description, style=excluded.style, emoji=excluded.emoji,
          vegan_option=excluded.vegan_option, position=excluded.position,
          glassware=excluded.glassware, glassware_image=excluded.glassware_image,
          image=excluded.image, category=excluded.category, alcohol_percent=excluded.alcohol_percent
    """, menu)
    db.commit()


def active_event(db=None):
    db = db or get_db()
    return db.execute("SELECT * FROM events WHERE status='Active' ORDER BY id DESC LIMIT 1").fetchone()


@app.before_request
def prepare_request():
    init_db()
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(24)


@app.context_processor
def inject_csrf():
    return {"csrf_token": session.get("csrf", "")}


@app.before_request
def protect_posts():
    if request.method == "POST" and request.form.get("csrf_token") != session.get("csrf"):
        abort(400, "Please refresh the page and try again.")


def guest_required(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        event = active_event()
        if not session.get("guest") or session.get("event_id") != event["id"]:
            session.clear()
            session["csrf"] = secrets.token_urlsafe(24)
            return redirect(url_for("login"))
        return fn(*args, **kwargs)
    return wrapped


def host_required(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        if not session.get("host"):
            return redirect(url_for("host_login"))
        return fn(*args, **kwargs)
    return wrapped


@app.get("/")
def index():
    if session.get("host"):
        return redirect(url_for("dashboard"))
    if session.get("guest"):
        return redirect(url_for("menu"))
    return render_template("landing.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        name = request.form.get("name", "").strip()[:40]
        code = request.form.get("party_code", "")
        if code == app.config["PARTY_CODE"] and name:
            session.clear()
            session["csrf"] = secrets.token_urlsafe(24)
            session["guest"] = name
            session["guest_key"] = name.casefold()
            session["event_id"] = active_event()["id"]
            return redirect(url_for("menu"))
        flash("That name or party code doesn’t look right. Try again.", "error")
    return render_template("login.html", event=active_event())


@app.get("/menu")
@guest_required
def menu():
    db = get_db()
    event = active_event(db)
    cocktails = db.execute("SELECT * FROM cocktails WHERE available=1 ORDER BY position").fetchall()
    round_row = db.execute("SELECT * FROM rounds WHERE status='Open' AND event_id=? ORDER BY id DESC LIMIT 1", (event["id"],)).fetchone()
    existing_order = None
    existing_order_items = []
    if round_row:
        existing_order = db.execute("SELECT * FROM orders WHERE round_id=? AND lower(guest)=lower(?) ORDER BY id LIMIT 1", (round_row["id"], session["guest"])).fetchone()
        if existing_order:
            existing_order_items = db.execute("SELECT * FROM order_items WHERE order_id=? ORDER BY id", (existing_order["id"],)).fetchall()
    return render_template("menu.html", cocktails=cocktails, cocktail_sections=group_menu_sections(cocktails), round=round_row, existing_order=existing_order, existing_order_items=existing_order_items, event=event)


@app.post("/order")
@guest_required
def place_order():
    db = get_db()
    event = active_event(db)
    round_row = db.execute("SELECT * FROM rounds WHERE status='Open' AND event_id=? ORDER BY id DESC LIMIT 1", (event["id"],)).fetchone()
    if not round_row:
        flash("There isn’t an open round right now.", "error")
        return redirect(url_for("menu"))
    already_ordered = db.execute("SELECT id FROM orders WHERE round_id=? AND lower(guest)=lower(?) ORDER BY id LIMIT 1", (round_row["id"], session["guest"])).fetchone()
    if already_ordered:
        return redirect(url_for("order_confirmation", order_id=already_ordered["id"]))
    cocktail_id = request.form.get("cocktail_id", "")
    cocktail = db.execute("SELECT * FROM cocktails WHERE id=? AND available=1", (cocktail_id,)).fetchone()
    if not cocktail:
        flash("Choose one available drink for this round.", "error")
        return redirect(url_for("menu"))
    note = request.form.get("note", "").strip()[:240]
    cur = db.execute("INSERT INTO orders(guest,note,status,created_at,round_id,guest_key,event_id) VALUES(?,?,'New',?,?,?,?)", (session["guest"], note, datetime.now().strftime("%Y-%m-%d %H:%M"), round_row["id"], session.get("guest_key"), event["id"]))
    vegan_option = int(bool(cocktail["vegan_option"]) and request.form.get(f"vegan_{cocktail_id}") == "1")
    db.execute("INSERT INTO order_items(order_id,cocktail_id,cocktail_name,quantity,vegan_option) VALUES(?,?,?,1,?)", (cur.lastrowid, cocktail["id"], cocktail["name"], vegan_option))
    db.commit()
    return redirect(url_for("order_confirmation", order_id=cur.lastrowid))


@app.get("/order/<int:order_id>")
@guest_required
def order_confirmation(order_id):
    db = get_db()
    order = db.execute("SELECT * FROM orders WHERE id=? AND event_id=? AND lower(guest)=lower(?)", (order_id, session.get("event_id"), session["guest"])).fetchone()
    if not order:
        abort(404)
    items = db.execute("SELECT * FROM order_items WHERE order_id=?", (order_id,)).fetchall()
    round_row = db.execute("SELECT name FROM rounds WHERE id=?", (order["round_id"],)).fetchone() if order["round_id"] else None
    return render_template("confirmation.html", order=order, items=items, round_name=round_row["name"] if round_row else "Past order", confirmation_message=secrets.choice(ORDER_CONFIRMATION_MESSAGES))


@app.route("/order/<int:order_id>/edit", methods=["GET", "POST"])
@guest_required
def edit_order(order_id):
    db = get_db()
    order = db.execute("SELECT * FROM orders WHERE id=? AND event_id=? AND lower(guest)=lower(?)", (order_id, session.get("event_id"), session["guest"])).fetchone()
    if not order:
        abort(404)
    if order["status"] != "New":
        flash("This order can only be changed while its status is New.", "error")
        return redirect(url_for("order_confirmation", order_id=order_id))
    current_item = db.execute("SELECT * FROM order_items WHERE order_id=? ORDER BY id LIMIT 1", (order_id,)).fetchone()
    cocktails = db.execute("SELECT * FROM cocktails WHERE available=1 ORDER BY position").fetchall()
    if request.method == "POST":
        cocktail = db.execute("SELECT * FROM cocktails WHERE id=? AND available=1", (request.form.get("cocktail_id", ""),)).fetchone()
        if not cocktail:
            flash("Choose one available drink.", "error")
            return render_template("edit_order.html", order=order, cocktails=cocktails, cocktail_sections=group_menu_sections(cocktails), current_item=current_item)
        vegan_option = int(bool(cocktail["vegan_option"]) and request.form.get(f"vegan_{cocktail['id']}") == "1")
        cursor = db.execute("UPDATE orders SET note=? WHERE id=? AND status='New'", (request.form.get("note", "").strip()[:240], order_id))
        if cursor.rowcount != 1:
            db.rollback()
            flash("This order has started preparing, so it can’t be changed now.", "error")
            return redirect(url_for("order_confirmation", order_id=order_id))
        db.execute("DELETE FROM order_items WHERE order_id=?", (order_id,))
        db.execute("INSERT INTO order_items(order_id,cocktail_id,cocktail_name,quantity,vegan_option) VALUES(?,?,?,1,?)", (order_id, cocktail["id"], cocktail["name"], vegan_option))
        db.commit()
        flash("Your order was updated.", "success")
        return redirect(url_for("order_confirmation", order_id=order_id))
    return render_template("edit_order.html", order=order, cocktails=cocktails, cocktail_sections=group_menu_sections(cocktails), current_item=current_item)


@app.get("/my-orders")
@guest_required
def my_orders():
    db = get_db()
    orders = db.execute("""
        SELECT orders.*, rounds.name AS round_name FROM orders
        LEFT JOIN rounds ON rounds.id=orders.round_id
        WHERE orders.event_id=? AND lower(orders.guest)=lower(?)
        ORDER BY orders.id DESC
    """, (session.get("event_id"), session["guest"])).fetchall()
    result = []
    for order in orders:
        entry = dict(order)
        entry["items"] = db.execute("SELECT * FROM order_items WHERE order_id=?", (order["id"],)).fetchall()
        result.append(entry)
    return render_template("history.html", orders=result)


@app.get("/host/login")
@app.post("/host/login")
def host_login():
    if request.method == "POST":
        if secrets.compare_digest(request.form.get("host_code", ""), app.config["HOST_CODE"]):
            session.clear()
            session["csrf"] = secrets.token_urlsafe(24)
            session["host"] = True
            return redirect(url_for("dashboard"))
        flash("That host code didn’t match. Try again.", "error")
    return render_template("host_login.html")


@app.get("/host")
@host_required
def dashboard():
    db = get_db()
    event = active_event(db)
    orders = [dict(row) for row in db.execute("SELECT * FROM orders WHERE event_id=? ORDER BY id DESC LIMIT 100", (event["id"],)).fetchall()]
    for order in orders:
        order["items"] = db.execute("SELECT * FROM order_items WHERE order_id=?", (order["id"],)).fetchall()
    cocktails = db.execute("SELECT * FROM cocktails ORDER BY position").fetchall()
    rounds = db.execute("SELECT * FROM rounds WHERE event_id=? ORDER BY id DESC LIMIT 20", (event["id"],)).fetchall()
    current_round = db.execute("SELECT * FROM rounds WHERE status='Open' AND event_id=? ORDER BY id DESC LIMIT 1", (event["id"],)).fetchone()
    events = db.execute("SELECT * FROM events ORDER BY id DESC LIMIT 30").fetchall()
    return render_template("dashboard.html", orders=orders, cocktails=cocktails, rounds=rounds, current_round=current_round, event=event, events=events)


@app.get("/host/recipes")
@host_required
def host_recipes():
    menu = load_menu()
    recipe_data = load_recipes()
    recipes = []
    for drink in menu:
        recipe = recipe_data.get(drink[0], {})
        recipes.append({
            "id": drink[0],
            "name": drink[1],
            "glassware": drink[8],
            "glassware_image": drink[9],
            "ingredients": recipe.get("ingredients", []),
            "preparation": recipe.get("preparation", []),
        })
    return render_template("recipes.html", recipes=recipes)


@app.post("/host/events/create")
@host_required
def create_event():
    name = request.form.get("name", "").strip()[:80]
    if not name:
        flash("Give this event a name first.", "error")
        return redirect(url_for("dashboard"))
    db = get_db()
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    db.execute("UPDATE rounds SET status='Closed', closed_at=? WHERE status='Open' AND event_id=?", (now, active_event(db)["id"]))
    db.execute("UPDATE events SET status='Archived' WHERE status='Active'")
    db.execute("INSERT INTO events(name,created_at,status) VALUES(?,?,'Active')", (name, now))
    db.commit()
    return redirect(url_for("dashboard"))


@app.post("/host/events/<int:event_id>/activate")
@host_required
def activate_event(event_id):
    db = get_db()
    target = db.execute("SELECT * FROM events WHERE id=?", (event_id,)).fetchone()
    if not target:
        abort(404)
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    db.execute("UPDATE rounds SET status='Closed', closed_at=? WHERE status='Open' AND event_id=(SELECT id FROM events WHERE status='Active')", (now,))
    db.execute("UPDATE events SET status='Archived' WHERE status='Active'")
    db.execute("UPDATE events SET status='Active' WHERE id=?", (event_id,))
    db.commit()
    return redirect(url_for("dashboard"))


@app.post("/host/rounds/open")
@host_required
def open_round():
    name = request.form.get("name", "").strip()[:60]
    if not name:
        flash("Give this round a name first.", "error")
        return redirect(url_for("dashboard"))
    db = get_db()
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    event = active_event(db)
    db.execute("UPDATE rounds SET status='Closed', closed_at=? WHERE status='Open' AND event_id=?", (now, event["id"]))
    db.execute("INSERT INTO rounds(name,status,created_at,event_id) VALUES(?,'Open',?,?)", (name, now, event["id"]))
    db.commit()
    return redirect(url_for("dashboard"))


@app.post("/host/rounds/<int:round_id>/close")
@host_required
def close_round(round_id):
    db = get_db()
    db.execute("UPDATE rounds SET status='Closed', closed_at=? WHERE id=? AND status='Open' AND event_id=?", (datetime.now().strftime("%Y-%m-%d %H:%M"), round_id, active_event(db)["id"]))
    db.commit()
    return redirect(url_for("dashboard"))


@app.post("/host/order/<int:order_id>/status")
@host_required
def update_status(order_id):
    status = request.form.get("status")
    if status not in {"New", "Preparing", "Ready", "Served"}:
        abort(400)
    db = get_db()
    db.execute("UPDATE orders SET status=? WHERE id=? AND event_id=?", (status, order_id, active_event(db)["id"]))
    db.commit()
    return redirect(url_for("dashboard"))


@app.post("/host/cocktail/<cocktail_id>/availability")
@host_required
def toggle_cocktail(cocktail_id):
    db = get_db()
    db.execute("UPDATE cocktails SET available=1-available WHERE id=?", (cocktail_id,))
    db.commit()
    return redirect(url_for("dashboard"))


@app.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("index"))


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "5000")), debug=False)
