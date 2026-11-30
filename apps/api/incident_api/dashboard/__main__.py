"""Initialize the private dashboard tables."""

import argparse
import asyncio
import os

import psycopg

from .store import DashboardStore


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["migrate"])
    parser.parse_args()
    try:
        asyncio.run(DashboardStore(os.environ["DATABASE_URL"]).migrate())
    except KeyError:
        parser.exit(1, "Set DATABASE_URL first.\n")
    except psycopg.Error:
        parser.exit(1, "Dashboard database migration failed.\n")
    print("Dashboard database is ready.")


if __name__ == "__main__":
    main()
