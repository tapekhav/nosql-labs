import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from time import monotonic

from pymongo import MongoClient
from pymongo.errors import PyMongoError


def run_worker(collection, deadline):
    cycles = 0
    while monotonic() < deadline:
        document_id = collection.insert_one({"version": 0}).inserted_id
        document_filter = {"_id": document_id}
        try:
            document = collection.find_one(document_filter)
            if document is None or document["version"] != 0:
                raise RuntimeError("Synthetic document read failed")
            update = collection.update_one(document_filter, {"$inc": {"version": 1}})
            if update.modified_count != 1:
                raise RuntimeError("Synthetic document update failed")
        finally:
            deletion = collection.delete_one(document_filter)
        if deletion.deleted_count != 1:
            raise RuntimeError("Synthetic document deletion failed")
        cycles += 1
    return cycles


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("host")
    parser.add_argument("port", type=int)
    parser.add_argument("seconds", type=int)
    config = parser.parse_args()
    if not 1 <= config.seconds <= 600:
        parser.error("seconds must be between 1 and 600")

    password = sys.stdin.read()
    if not password:
        parser.error("a MongoDB load password is required on stdin")

    workers = 4
    with MongoClient(
        config.host,
        config.port,
        username="lab_load",
        password=password,
        authSource="admin",
        serverSelectionTimeoutMS=5000,
        timeoutMS=5000,
    ) as client:
        client.admin.command("ping")
        collection = client.lab_archive.load_test
        with ThreadPoolExecutor(max_workers=workers) as executor:
            started = datetime.now(UTC)
            started_at = monotonic()
            deadline = started_at + config.seconds
            jobs = [executor.submit(run_worker, collection, deadline) for _ in range(workers)]
            cycles = sum(job.result() for job in jobs)
            finished = datetime.now(UTC)
            elapsed = monotonic() - started_at

    print(json.dumps({
        "collection": "lab_archive.load_test",
        "workers": workers,
        "started_utc": started.isoformat(timespec="seconds"),
        "finished_utc": finished.isoformat(timespec="seconds"),
        "duration_seconds": round(elapsed, 2),
        "insert": cycles,
        "find": cycles,
        "update": cycles,
        "delete": cycles,
    }))


if __name__ == "__main__":
    try:
        main()
    except PyMongoError as error:
        sys.exit(f"MongoDB load failed ({type(error).__name__})")
