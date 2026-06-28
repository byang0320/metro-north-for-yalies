# Import a Metro-North GTFS Schedule zip file into SQLite.
# This file is to be run once after dropping gtfsmnr.zip in the data/ folder:
#     python import_gtfs.py

import csv
import sqlite3
import zipfile
from pathlib import Path

from helpers import gtfs_time_to_seconds

ZIP_PATH = Path("data/gtfsmnr.zip")
DB_PATH = Path("data/metro_north.db")

# Define a SQL table for each GTFS file I care about
FILES_TO_IMPORT = {
    "stops.txt": """
        CREATE TABLE stops (
            stop_id TEXT PRIMARY KEY,
            stop_name TEXT,
            stop_lat TEXT,
            stop_lon TEXT,
            location_type TEXT,
            parent_station TEXT
        )
    """,
    "routes.txt": """
        CREATE TABLE routes (
            route_id TEXT PRIMARY KEY,
            route_short_name TEXT,
            route_long_name TEXT,
            route_type TEXT,
            route_color TEXT
        )
    """,
    "trips.txt": """
        CREATE TABLE trips (
            route_id TEXT,
            service_id TEXT,
            trip_id TEXT PRIMARY KEY,
            trip_short_name TEXT,
            trip_headsign TEXT,
            direction_id TEXT,
            shape_id TEXT
        )
    """,
    "stop_times.txt": """
        CREATE TABLE stop_times (
            trip_id TEXT,
            arrival_time TEXT,
            departure_time TEXT,
            arrival_seconds INTEGER,
            departure_seconds INTEGER,
            stop_id TEXT,
            stop_sequence TEXT
        )
    """,
    "calendar.txt": """
        CREATE TABLE calendar (
            service_id TEXT PRIMARY KEY,
            monday TEXT,
            tuesday TEXT,
            wednesday TEXT,
            thursday TEXT,
            friday TEXT,
            saturday TEXT,
            sunday TEXT,
            start_date TEXT,
            end_date TEXT
        )
    """,
    "calendar_dates.txt": """
        CREATE TABLE calendar_dates (
            service_id TEXT,
            date TEXT,
            exception_type TEXT
        )
    """,
}

# Keep only the columns I care about.
KEEP_COLUMNS = {
    "stops.txt": ["stop_id", "stop_name", "stop_lat", "stop_lon", "location_type", "parent_station"],
    "routes.txt": ["route_id", "route_short_name", "route_long_name", "route_type", "route_color"],
    "trips.txt": ["route_id", "service_id", "trip_id", "trip_short_name", "trip_headsign", "direction_id", "shape_id"],
    "stop_times.txt": ["trip_id", "arrival_time", "departure_time", "stop_id", "stop_sequence"],
    "calendar.txt": [
        "service_id", "monday", "tuesday", "wednesday", "thursday",
        "friday", "saturday", "sunday", "start_date", "end_date"
    ],
    "calendar_dates.txt": ["service_id", "date", "exception_type"],
}

# Map each GTFS filename to the SQLite table it should be imported into.
TABLE_NAMES = {
    "stops.txt": "stops",
    "routes.txt": "routes",
    "trips.txt": "trips",
    "stop_times.txt": "stop_times",
    "calendar.txt": "calendar",
    "calendar_dates.txt": "calendar_dates",
}

# Access function. Return an empty string when an optional GTFS column is absent.
def value(row: dict, column: str) -> str:
    return row.get(column, "")

# Import *one* GTFS text file from the zip archive into its SQLite table.
def import_file(db: sqlite3.Connection, archive: zipfile.ZipFile, filename: str) -> int:
    table = TABLE_NAMES[filename]
    columns = KEEP_COLUMNS[filename]

    with archive.open(filename) as raw_file:
        text_file = (line.decode("utf-8-sig") for line in raw_file)
        reader = csv.DictReader(text_file)

        count = 0
        for row in reader:
            values = [value(row, column) for column in columns]

            # stop_times.txt needs special treatment.
            # Store an extra calculation, seconds after midnight, so SQL can compare times later.
            if filename == "stop_times.txt":
                arrival_seconds = gtfs_time_to_seconds(row["arrival_time"])
                departure_seconds = gtfs_time_to_seconds(row["departure_time"])
                insert_columns = [
                    "trip_id", "arrival_time", "departure_time",
                    "arrival_seconds", "departure_seconds",
                    "stop_id", "stop_sequence"
                ]
                values = [
                    row["trip_id"], row["arrival_time"], row["departure_time"],
                    arrival_seconds, departure_seconds,
                    row["stop_id"], row["stop_sequence"]
                ]
            else:
                insert_columns = columns

            marks = ",".join("?" for _ in values)
            db.execute(
                f"INSERT INTO {table} ({','.join(insert_columns)}) VALUES ({marks})",
                values,
            )
            count += 1

    return count

# This is the main function (duh). It calls all of the functions I defined above.
def main() -> None:
    if not ZIP_PATH.exists():
        raise SystemExit(
            "Could not find data/gtfsmnr.zip. Copy your downloaded zip file "
            "into the data folder, then run this command again."
        )

    if DB_PATH.exists():
        DB_PATH.unlink()

    with sqlite3.connect(DB_PATH) as db, zipfile.ZipFile(ZIP_PATH) as archive:
        archived_names = set(archive.namelist())

        for filename, create_sql in FILES_TO_IMPORT.items():
            if filename not in archived_names:
                if filename in {"calendar.txt", "calendar_dates.txt"}:
                    continue
                raise SystemExit(f"Your GTFS zip is missing the required file {filename}.")

            db.execute(create_sql)
            number_imported = import_file(db, archive, filename)
            print(f"Imported {number_imported:,} rows from {filename}.")

        db.executescript(
            """
            CREATE INDEX idx_stop_names ON stops(stop_name);
            CREATE INDEX idx_trip_service ON trips(service_id);
            CREATE INDEX idx_stop_times_trip ON stop_times(trip_id);
            CREATE INDEX idx_stop_times_stop_departure
                ON stop_times(stop_id, departure_seconds);
            CREATE INDEX idx_calendar_dates_date ON calendar_dates(date);
            """
        )

    print(f"\nCreated {DB_PATH}. You can now run: flask --app app run --debug")


if __name__ == "__main__":
    main()
