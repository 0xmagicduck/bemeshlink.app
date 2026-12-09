"""Import SQLite stores into an empty PostgreSQL database from consistent read transactions."""
from __future__ import annotations

import argparse
from contextlib import closing
import os
from pathlib import Path
import sqlite3

import psycopg
from psycopg import sql

from meshinsight import alerts, database, privobs, scan, store, wardrive


SCHEMAS = {
    'mesh': store.SCHEMA, 'wardrive': wardrive.SCHEMA, 'push': alerts.SCHEMA,
    'private_obs': privobs.SCHEMA, 'scan': scan.SCHEMA,
}


def import_database(pg, source, namespace, schema):
    with closing(sqlite3.connect(source.resolve().as_uri() + '?mode=ro', uri=True, timeout=60)) as src:
        src.execute('BEGIN')
        if src.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
            raise ValueError(f'Corrupt SQLite snapshot: {source}')
        pg.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(namespace)))
        pg.execute(sql.SQL('SET LOCAL search_path TO {}').format(sql.Identifier(namespace)))
        ddl = '\n'.join(line for line in database.ddl(schema).splitlines() if not line.lstrip().startswith('--'))
        statements = [statement.strip() for statement in ddl.split(';') if statement.strip()]
        for statement in statements:
            if statement.startswith('CREATE TABLE'):
                pg.execute(statement)
        source_tables = {row[0] for row in src.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        cols = pg.execute('''SELECT table_name, column_name, is_identity FROM information_schema.columns
                             WHERE table_schema=%s ORDER BY table_name, ordinal_position''', (namespace,))
        tables = {}
        for table, column, identity in cols:
            tables.setdefault(table, {})[column] = identity == 'YES'
        unknown = source_tables - tables.keys() - {'sqlite_sequence'}
        if unknown:
            raise ValueError(f'{source}: unknown tables {sorted(unknown)}')
        if not source_tables:
            raise ValueError(f'{source}: empty SQLite snapshot')
        for table in sorted(source_tables & tables.keys()):
            ident = sql.Identifier(table)
            if not table.isidentifier():
                raise ValueError(f'Invalid table: {table}')
            rows = src.execute(f'SELECT * FROM "{table}"')
            names = [col[0] for col in rows.description]
            if set(names) - tables[table].keys():
                raise ValueError(f'{source}: unknown columns in {table}')
            cols = sql.SQL(', ').join(map(sql.Identifier, names))
            count = 0
            with pg.cursor() as cur, cur.copy(sql.SQL('COPY {} ({}) FROM STDIN').format(ident, cols)) as copy:
                for row in rows:
                    copy.write_row(row)
                    count += 1
            loaded = pg.execute(sql.SQL('SELECT count(*) FROM {}').format(ident)).fetchone()[0]
            if count != loaded:
                raise ValueError(f'{namespace}.{table}: expected {count}, found {loaded}')
            for name, identity in tables[table].items():
                if identity and loaded:
                    maximum = pg.execute(sql.SQL('SELECT max({}) FROM {}').format(sql.Identifier(name), ident)).fetchone()[0]
                    pg.execute('SELECT setval(pg_get_serial_sequence(%s, %s), %s)', (table, name, maximum))
            print(f'{namespace}.{table}: {loaded:,}', flush=True)
        for statement in statements:
            if not statement.startswith('CREATE TABLE'):
                pg.execute(statement)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('snapshot_root', type=Path)
    args = parser.parse_args()
    root = args.snapshot_root.resolve(strict=True)
    os.environ['MESHINSIGHT_POSTGRES_ROOT'] = str(root)
    dsn = os.environ['MESHINSIGHT_POSTGRES_DSN']
    required = ('data/mesh.db', 'data/wardrive.db', 'data/push.db', 'data/private.db', 'scan/scan.db',
                'regions/be/data/state.db')
    for name in required:
        if not (root / name).is_file():
            raise SystemExit(f'Snapshot missing {name}')
    sources = [root / name for name in required]
    sources.extend(path for path in sorted(root.glob('regions/*/data/state.db')) if path not in sources)
    with psycopg.connect(dsn) as pg:
        for source in sources:
            namespace = database.schema_for(source)
            import_database(pg, source, namespace, SCHEMAS.get(namespace, store.SCHEMA))


if __name__ == '__main__':
    main()
