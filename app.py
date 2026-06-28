from datetime import datetime, date
from pathlib import Path
from zoneinfo import ZoneInfo

from flask import Flask, render_template, request

from helpers import find_upcoming_trains, format_duration, format_gtfs_time, get_station_names

app = Flask(__name__)

DB_PATH = Path("data/metro_north.db")
NY_TIMEZONE = ZoneInfo("America/New_York")

# Convert raw GTFS seconds into normal looking times, for example, 61200 seconds is 5:00 PM.
@app.template_filter("gtfs_time")
def gtfs_time_filter(seconds):
    return format_gtfs_time(seconds)

# Converts number of seconds back into relative duration of time, for example, 1h 52m.
@app.template_filter("duration")
def duration_filter(seconds):
    return format_duration(seconds)


@app.route("/")
def index():
    # Load station names for both dropdowns
    stations = get_station_names(DB_PATH) if DB_PATH.exists() else []
    return render_template("index.html", stations=stations, db_exists=DB_PATH.exists())


@app.route("/trains")
def trains():
    if not DB_PATH.exists():
        return render_template(
            "error.html",
            message="No database found yet. Run: python import_gtfs.py"
        ), 400

    # Pull the user's search choices out of the URL query string.
    # Defaults to New Haven --> Grand Central, which is useful for Yale students like me.
    origin = request.args.get("origin", "New Haven").strip()
    destination = request.args.get("destination", "Grand Central").strip()
    selected_date_text = request.args.get("date", "").strip()
    selected_time_text = request.args.get("time", "").strip()

    now = datetime.now(NY_TIMEZONE)
    try:
        selected_date = date.fromisoformat(selected_date_text) if selected_date_text else now.date()
    except ValueError:
        return render_template("error.html", message="Please enter a valid date."), 400

    if selected_time_text:
        try:
            # Convert the selected departure time into seconds after midnight
            # That's how helpers.py compares times in the GTFS database!
            hour, minute = map(int, selected_time_text.split(":"))
            after_seconds = hour * 3600 + minute * 60
        except ValueError:
            return render_template("error.html", message="Please enter a valid time."), 400
    elif selected_date == now.date():
        # If the person searches for today but leaves the time blank, search from the current time instead of all day.
        after_seconds = now.hour * 3600 + now.minute * 60 + now.second
    else:
        # Search starting from midnight on all other days
        after_seconds = 0

    try:
        # Now hand the actual transit question to helpers.py.
        # "Please return a list of all trains that leave ORIGIN, arrive at DESTINATION, on this specific date, and after this specific time."
        results, matched_origin, matched_destination = find_upcoming_trains(
            DB_PATH,
            origin=origin,
            destination=destination,
            travel_date=selected_date,
            after_seconds=after_seconds,
        )
    except ValueError as exc:
        return render_template("error.html", message=str(exc)), 400

    # Send results to table page
    return render_template(
        "trains.html",
        results=results,
        origin=matched_origin,
        destination=matched_destination,
        travel_date=selected_date,
        searched_after=format_gtfs_time(after_seconds),
    )


if __name__ == "__main__":
    app.run(debug=True)
