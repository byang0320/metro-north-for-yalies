import re
import sqlite3
from datetime import date, timedelta
from pathlib import Path


DAY_COLUMNS = [
    "monday", "tuesday", "wednesday", "thursday",
    "friday", "saturday", "sunday"
]

# NYC terminals to consider. For now, this is just Grand Central.
# If I add LIRR service later, Penn Station could also be added.
NYC_TERMINAL_KEYWORDS = [
    "grand central",
    "grand central terminal",
]

SECONDS_PER_DAY = 24 * 3600

# A displayed service day begins at 2:00 AM and ends at 2:00 AM on the following calendar date.
SERVICE_DAY_START = 0 * 3600
END_OF_SERVICE_DAY = 26 * 3600

# Convert a GTFS HH:MM:SS time to seconds after midnight.
# GTFS uses hours larger than 23 for trips continuing after midnight (for example, 25:37:00 for 1:37 AM).
def gtfs_time_to_seconds(value: str) -> int:
    hours, minutes, seconds = map(int, value.split(":"))
    return hours * 3600 + minutes * 60 + seconds


# Format seconds-after-midnight into a readable clock time; for example, 61200 returns 5:00 PM.
def format_gtfs_time(seconds: int) -> str:
    if seconds is None:
        return ""
    hours = seconds // 3600
    minutes = (seconds % 3600) // 60
    display_hours = hours % 24
    suffix = "AM" if display_hours < 12 else "PM"
    twelve_hour = display_hours % 12 or 12
    next_day = " (+1 day)" if hours >= 24 else ""
    return f"{twelve_hour}:{minutes:02d} {suffix}{next_day}"


def format_duration(seconds: int) -> str:
    hours = seconds // 3600
    minutes = (seconds % 3600) // 60
    return f"{hours}h {minutes:02d}m"


def connect(db_path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(db_path)
    connection.row_factory = sqlite3.Row
    return connection

# Perform as SQL query search to collect all station names as a Python list, for the homepage dropdowns.
def get_station_names(db_path: Path) -> list[str]:
    with connect(db_path) as db:
        rows = db.execute(
            """
            SELECT DISTINCT stop_name
            FROM stops
            WHERE stop_name IS NOT NULL
              AND stop_name != ''
              AND (
                    location_type IS NULL
                    OR location_type = ''
                    OR location_type = '0'
                    OR location_type = '1'
                  )
            ORDER BY stop_name
            """
        ).fetchall()
    return [row["stop_name"] for row in rows]


# Perform an SQL query search to find a station by exact name first, then by partial search.
def _find_stop_ids(db: sqlite3.Connection, station_search: str) -> tuple[list[str], str]:
    exact_rows = db.execute(
        """
        SELECT stop_id, stop_name
        FROM stops
        WHERE lower(stop_name) = lower(?)
        """,
        (station_search,),
    ).fetchall()

    if exact_rows:
        return [row["stop_id"] for row in exact_rows], exact_rows[0]["stop_name"]

    partial_rows = db.execute(
        """
        SELECT stop_id, stop_name
        FROM stops
        WHERE lower(stop_name) LIKE lower(?)
        ORDER BY stop_name
        """,
        (f"%{station_search}%",),
    ).fetchall()

    names = sorted({row["stop_name"] for row in partial_rows})
    if not names:
        raise ValueError(f'No station matching "{station_search}" was found.')
    if len(names) > 1:
        choices = ", ".join(names[:6])
        raise ValueError(
            f'"{station_search}" matches multiple stations: {choices}. '
            "Please use a more specific station name."
        )

    return [row["stop_id"] for row in partial_rows], names[0]


# Perform an SQL query search to get the GTFS service_id values operating on a specific date.
def active_service_ids(db: sqlite3.Connection, travel_date: date) -> set[str]:
    date_string = travel_date.strftime("%Y%m%d")
    weekday = DAY_COLUMNS[travel_date.weekday()]
    service_ids: set[str] = set()

    has_calendar = db.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='calendar'"
    ).fetchone()

    if has_calendar:
        rows = db.execute(
            f"""
            SELECT service_id
            FROM calendar
            WHERE start_date <= ?
              AND end_date >= ?
              AND {weekday} = '1'
            """,
            (date_string, date_string),
        ).fetchall()
        service_ids.update(row["service_id"] for row in rows)

    has_exceptions = db.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='calendar_dates'"
    ).fetchone()

    if has_exceptions:
        exceptions = db.execute(
            """
            SELECT service_id, exception_type
            FROM calendar_dates
            WHERE date = ?
            """,
            (date_string,),
        ).fetchall()
        for row in exceptions:
            if row["exception_type"] == "1":
                service_ids.add(row["service_id"])
            elif row["exception_type"] == "2":
                service_ids.discard(row["service_id"])

    return service_ids


# Identifies if a string is considered a NYC terminal or not (defined at the top of this file).
# It only includes Grand Central.
def is_nyc_terminal(station_name: str) -> bool:
    lower_name = station_name.lower()
    return any(keyword in lower_name for keyword in NYC_TERMINAL_KEYWORDS)

# Classify a Metro-North trip as Peak or Non-Peak for fare purposes.
# The rules set forth by the MTA are:
# - Weekends are Non-Peak.
# - Weekday trains arriving at NYC terminals from 6:00 AM to 10:00 AM are Peak.
# - Weekday trains departing NYC terminals from 4:00 PM to 8:00 PM are Peak.
# - On Metro-North, weekday trains leaving Grand Central from 6:00 AM to 9:00 AM are also Peak.
# Unfortunately, holiday detection is not implemented yet, so holidays that fall on weekdays may still classify by weekday rush-hour rules until I add a holiday calendar.
def classify_fare_type(
    origin_name: str,
    destination_name: str,
    departure_seconds: int,
    arrival_seconds: int,
    travel_date: date,
) -> str:
    if travel_date.weekday() >= 5:
        return "Non-Peak"

    six_am = 6 * 3600
    nine_am = 9 * 3600
    ten_am = 10 * 3600
    four_pm = 16 * 3600
    eight_pm = 20 * 3600

    origin_is_terminal = is_nyc_terminal(origin_name)
    destination_is_terminal = is_nyc_terminal(destination_name)

    arrives_nyc_morning_rush = destination_is_terminal and six_am <= arrival_seconds < ten_am
    departs_nyc_evening_rush = origin_is_terminal and four_pm <= departure_seconds < eight_pm
    leaves_grand_central_morning = origin_is_terminal and six_am <= departure_seconds < nine_am

    if arrives_nyc_morning_rush or departs_nyc_evening_rush or leaves_grand_central_morning:
        return "Peak"

    return "Non-Peak"

# Return the train number for a specific ride.
# MTA railroad GTFS feeds often include trip_short_name for the public train number.
# If it is absent, this function falls back to the first 3-5 digit sequence in trip_id.
def train_number_from_trip(row: sqlite3.Row) -> str:
    trip_short_name = row["trip_short_name"] if "trip_short_name" in row.keys() else ""
    if trip_short_name:
        return trip_short_name

    trip_id = row["trip_id"] or ""
    match = re.search(r"\b\d{3,5}\b", trip_id)
    if match:
        return match.group(0)

    return trip_id

# This is the big query search that digs into the Metro North database created by import_gtfs.py.
# It searches for all trains that depart a specific station, arrive at a certain station, with some date and time constraints, and ordered by departure time.
def find_upcoming_trains(db_path: Path, origin: str, destination: str, travel_date: date, after_seconds: int, end_seconds: int = END_OF_SERVICE_DAY) -> tuple[list[dict], str, str]:
    with connect(db_path) as db:
        origin_ids, origin_name = _find_stop_ids(db, origin)
        destination_ids, destination_name = _find_stop_ids(db, destination)

        origin_marks = ",".join("?" for _ in origin_ids)
        destination_marks = ",".join("?" for _ in destination_ids)

        def query_rows(services: set[str], start_seconds: int, stop_seconds: int) -> list[sqlite3.Row]:
            if not services or start_seconds >= stop_seconds:
                return []

            service_marks = ",".join("?" for _ in services)

            query = f"""
                SELECT
                    t.trip_id,
                    t.trip_short_name,
                    t.trip_headsign,
                    t.route_id,
                    start.departure_seconds,
                    finish.arrival_seconds,
                    finish.arrival_seconds
                        - start.departure_seconds AS travel_seconds
                FROM trips AS t
                JOIN stop_times AS start
                    ON start.trip_id = t.trip_id
                JOIN stop_times AS finish
                    ON finish.trip_id = t.trip_id
                WHERE start.stop_id IN ({origin_marks})
                  AND finish.stop_id IN ({destination_marks})
                  AND CAST(start.stop_sequence AS INTEGER)
                      < CAST(finish.stop_sequence AS INTEGER)
                  AND t.service_id IN ({service_marks})
                  AND start.departure_seconds >= ?
                  AND start.departure_seconds < ?
                ORDER BY start.departure_seconds
            """

            parameters = (origin_ids + destination_ids + sorted(services) + [start_seconds, stop_seconds])

            return db.execute(query, parameters).fetchall()

        # Part 1: selected calendar date, beginning no earlier than 2:00 AM
        # This prevents Tuesday 12:xx and 1:xx AM trains from appearing in Tuesday's displayed service day
        current_services = active_service_ids(db, travel_date)

        current_start = max(after_seconds, SERVICE_DAY_START)

        current_rows = query_rows(current_services, current_start, end_seconds)

        tagged_rows = [{"row": row, "offset": 0, "actual_date": travel_date} for row in current_rows]

        # Part 2: 12:00 AM through 2:00 AM on the next calendar date
        # These rows belong at the bottom of the selected service day
        next_date = travel_date + timedelta(days=1)
        next_services = active_service_ids(db, next_date)

        next_day_cutoff = end_seconds - SECONDS_PER_DAY

        next_rows = query_rows(next_services, 0, next_day_cutoff)

        tagged_rows.extend({"row": row, "offset": SECONDS_PER_DAY, "actual_date": next_date} for row in next_rows)

    # Convert next-date 00:xx departures into 24:xx internally so they sort after the selected date's evening trains
    tagged_rows.sort(key=lambda item: (item["row"]["departure_seconds"] + item["offset"]))

    results = []
    seen_trains = set()

    for item in tagged_rows:
        row = item["row"]
        offset = item["offset"]
        actual_date = item["actual_date"]

        departure_seconds = row["departure_seconds"] + offset
        arrival_seconds = row["arrival_seconds"] + offset
        train_number = train_number_from_trip(row)

        # Some feeds may represent an after-midnight trip both as 24:xx on the selected date and 00:xx on the following date
        duplicate_key = (train_number, row["route_id"], departure_seconds, arrival_seconds)

        if duplicate_key in seen_trains:
            continue

        seen_trains.add(duplicate_key)

        result = dict(row)
        result["departure_seconds"] = departure_seconds
        result["arrival_seconds"] = arrival_seconds
        result["train_number"] = train_number
        result["fare_type"] = classify_fare_type(origin_name=origin_name, destination_name=destination_name, departure_seconds=row["departure_seconds"], arrival_seconds=row["arrival_seconds"], travel_date=actual_date)

        results.append(result)

    return results, origin_name, destination_name