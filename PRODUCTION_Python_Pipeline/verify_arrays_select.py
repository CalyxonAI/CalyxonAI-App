#!/usr/bin/env python3
import csv
import os
import sys
try:
    import psycopg2
except Exception:
    print('psycopg2 not installed', file=sys.stderr)
    raise

# Read DB config from Database_Connection.csv
script_dir = os.path.dirname(os.path.abspath(__file__))
cfg_path = os.path.join(script_dir, 'Database_Connection.csv')
if not os.path.isfile(cfg_path):
    print('Database_Connection.csv not found', file=sys.stderr)
    raise SystemExit(1)

with open(cfg_path, 'r', encoding='utf-8') as f:
    reader = csv.DictReader(f)
    cfg = next(reader)

host = cfg['DB_HOST'].strip()
port = int(cfg['DB_PORT'].strip())
user = cfg['DB_USER'].strip()
password = cfg['DB_PASSWORD'].strip()
dbname = cfg['DB_NAME'].strip()
schema = cfg.get('DB_SCHEMA', 'public').strip() or 'public'

conn = psycopg2.connect(host=host, port=port, user=user, password=password, database=dbname)
cur = conn.cursor()
cur.execute(f"SET search_path TO {schema}")

print('Selecting sample rows from', f"{schema}.opportunities_unique")
try:
    cur.execute("SELECT tags, sources FROM opportunities_unique LIMIT 10")
except Exception as e:
    print('Query failed:', e, file=sys.stderr)
    conn.close()
    raise

rows = cur.fetchall()
for i, (tags, sources) in enumerate(rows, 1):
    print(f'Row {i}:')
    print('  tags type:', type(tags), 'value:', repr(tags))
    print('  sources type:', type(sources), 'value:', repr(sources))

conn.close()
print('Done')
