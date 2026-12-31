# Bareli’s Bar

A small Flask party drink ordering app for local gatherings. Guests join with a name and party code, order one drink per open round, and can review order statuses and past orders. The host can create events, name and open rounds, and review archived events from the dashboard. Orders and menu availability are stored in a local SQLite database.

## Run it

1. Install Python 3.10 or newer.
2. In this folder, create and activate a virtual environment, then install dependencies:

   ```powershell
   py -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   ```

3. Start the app:

   ```powershell
   py app.py
   ```

4. On the host computer, open `http://127.0.0.1:5000`. Guests on the same Wi-Fi can open `http://HOST-COMPUTER-IP:5000`. Find the host computer's local IPv4 address with `ipconfig`.
5. The guest page is `/`. The host dashboard is at `/host`.

The first run creates `cocktail_party.db` and loads the drinks listed in `menu.json`. The guest code is `guest`, the host code is `host`, and the Flask session key is set in `app.py`. Keep this app on a trusted private LAN. The party codes are shared access codes, not individual accounts. Existing order history stays in the database when the menu changes.

## Customize the menu

Edit `menu.json` to add, rename, or remove drinks. Drinks appear in the same order as their entries in the file. Each drink needs `id`, `name`, `ingredients`, `description`, `style`, `image`, `glassware`, `glassware_image`, `category` (`Alcoholic` or `Non-Alcoholic`), and `abv` for alcoholic drinks only (an approximate percentage), and a true/false `vegan_option` field. `image` must match a PNG filename in `static/ingredients/`; `glassware_image` must match a PNG filename in `static/glassware/`. Set `vegan_option` to `true` to show guests a vegan toggle for that drink. Use a unique lowercase ID with hyphens, such as `berry-fizz`. The app reads the JSON on each request, so saved changes appear on the next page load without changing Python code. Edit `recipes.json` to add ingredients and preparation steps for the host recipe page; recipe entries are keyed by the same drink IDs. Removing a drink hides it from the menu; order history keeps the drink name recorded at order time. Guests can edit an order while its status is `New`; changing it to `Preparing` locks it. The host creates and switches events in the dashboard. Each event has separate orders and rounds; creating one archives the active event and starts with no orders or rounds. Guests are prompted to sign in again after an event switch. Within an event, a guest's name is their identity for order history and the one-order-per-round limit, so guests should use distinct names. The host opens and closes named rounds in the dashboard; opening a new round closes any currently open round in that event.
