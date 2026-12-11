import os

import psycopg

with psycopg.connect(os.environ["DATABASE_URL"], connect_timeout=10) as conn:
    row = conn.execute("SELECT 1").fetchone()
    print(row)