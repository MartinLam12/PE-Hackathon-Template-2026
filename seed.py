import argparse
import csv
import os
from pathlib import Path

from app import create_app
from app.database import db
from app.models import Event, ShortURL, User

SEED_DIR = Path(os.environ.get("SEED_DIR", "seed_data"))


def load_csv(model, filename, fields):
    with (SEED_DIR / filename).open(newline="") as file:
        rows = csv.DictReader(file)
        model.insert_many(
            [{field: row[field] or None for field in fields} for row in rows]
        ).on_conflict_ignore().execute()


def sync_sequence(model):
    """Advance a table's id sequence past the rows we just inserted.

    The CSVs carry explicit `id` values, and Postgres does not move a
    serial sequence when a row supplies its own id. Left alone, the
    sequence stays at 1 while ids 1..N exist, so the first INSERT that
    lets Postgres choose an id collides with seeded data. For `POST
    /urls` that surfaces as a 503 on a freshly seeded database, once per
    request, until the sequence has burned past the seeded ids.
    """
    table = model._meta.table_name
    db.execute_sql(
        f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), "  # noqa: S608
        f"COALESCE((SELECT MAX(id) FROM {table}), 1))"
    )


def seed(if_empty=False):
    app = create_app()
    with app.app_context():
        db.connect(reuse_if_open=True)

        if if_empty and ShortURL.table_exists() and ShortURL.select().count():
            # Already seeded (or at least in use) — the compose `seed` service
            # runs this on every `up`, so it must be a no-op on warm stacks.
            db.close()
            return

        db.create_tables([User, ShortURL, Event])
        load_csv(User, "users.csv", ["id", "username", "email", "created_at"])
        load_csv(
            ShortURL,
            "urls.csv",
            [
                "id",
                "user_id",
                "short_code",
                "original_url",
                "title",
                "is_active",
                "created_at",
                "updated_at",
            ],
        )
        load_csv(
            Event,
            "events.csv",
            ["id", "url_id", "user_id", "event_type", "timestamp", "details"],
        )

        for model in (User, ShortURL, Event):
            sync_sequence(model)

        db.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--if-empty",
        action="store_true",
        help="Skip seeding when the urls table already has rows",
    )
    args = parser.parse_args()
    seed(if_empty=args.if_empty)
