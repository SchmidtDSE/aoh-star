"""Run the AOH and START builds with DuckDB.

AOH is built one h0 partition at a time, which is the unit a cluster job fans out over (122 base
cells, about 30 of them land-free). Within a partition the inputs are staged once and AOH is
computed block by block (res-3 parents by default), so memory stays bounded.
"""

import os
import time

import duckdb

from . import sql
from .sources import Sources


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def connect(threads: int | None = None, memory_limit: str | None = None) -> duckdb.DuckDBPyConnection:
    """A DuckDB connection that reads the public catalog and, with credentials, writes to S3.

    AOH_STAR_S3_ENDPOINT selects the endpoint for s3://public-* (default: the public NRP endpoint;
    inside the cluster use rook-ceph-rgw-nautiluss3.rook with AOH_STAR_S3_SSL=false). Writes to
    other buckets use AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY at AOH_STAR_WRITE_ENDPOINT
    (default: the read endpoint), scoped to AOH_STAR_WRITE_SCOPE.
    """
    con = duckdb.connect()
    con.execute("INSTALL h3 FROM community; LOAD h3; INSTALL httpfs; LOAD httpfs;")
    con.execute("SET preserve_insertion_order = false")
    if threads:
        con.execute(f"SET threads = {int(threads)}")
    if memory_limit:
        con.execute(f"SET memory_limit = '{memory_limit}'")
    endpoint = os.environ.get("AOH_STAR_S3_ENDPOINT", "s3-west.nrp-nautilus.io")
    ssl = os.environ.get("AOH_STAR_S3_SSL", "true").lower() != "false"
    con.execute(f"""CREATE SECRET catalog (TYPE s3, ENDPOINT '{endpoint}', URL_STYLE 'path',
                    USE_SSL {str(ssl).lower()}, SCOPE 's3://public-')""")
    key, secret = os.environ.get("AWS_ACCESS_KEY_ID"), os.environ.get("AWS_SECRET_ACCESS_KEY")
    if key and secret:
        con.execute(
            """CREATE SECRET writer (TYPE s3, KEY_ID ?, SECRET ?, ENDPOINT ?, URL_STYLE 'path',
               USE_SSL ?, REGION ?, SCOPE ?)""",
            [key, secret, os.environ.get("AOH_STAR_WRITE_ENDPOINT", endpoint), ssl,
             os.environ.get("AWS_REGION", "us-east-1"), os.environ.get("AOH_STAR_WRITE_SCOPE", "s3://")],
        )
    return con


def stage_species(con, src: Sources, categories=tuple(sql.STAR_WEIGHTS)):
    con.execute(f"CREATE OR REPLACE TABLE species AS {sql.species_sql(f'read_parquet({src.taxonomy!r})', categories)}")
    con.execute(f"""CREATE OR REPLACE TABLE species_habitat AS
                    {sql.species_habitat_sql('species', f'read_parquet({src.crosswalk!r})')}""")


def aoh_partition(h0: int, out: str, src: Sources = Sources(), block_res: int = 3,
                  categories=tuple(sql.STAR_WEIGHTS), con=None, overwrite: bool = False) -> int:
    """Write AOH (id_no, h8, aoh_km2) for one h0 partition to <out>/h0=<h0>/data_0.parquet.

    Returns the number of rows written. A partition with no habitat cells writes nothing. A
    partition already present at `out` is not recomputed unless `overwrite` is set; the rows it
    holds are returned instead.
    """
    if not 0 <= block_res <= 5:
        raise ValueError("block_res must be 0-5: ranges are indexed as coarse as res 5")
    con = con or connect()
    path = f"{out.rstrip('/')}/h0={h0}/data_0.parquet"
    if not overwrite:
        try:
            n = con.execute(f"SELECT COUNT(*) FROM read_parquet('{path}')").fetchone()[0]
            log(f"h0={h0}: already built ({n} rows) at {path}; skipping")
            return n
        except (duckdb.IOException, duckdb.HTTPException, duckdb.InvalidInputException):
            pass
    stage_species(con, src, categories)
    log("species", con.execute("SELECT COUNT(*) FROM species").fetchone()[0])

    con.execute(f"""CREATE OR REPLACE TABLE cells AS {sql.cells_sql(
        f"read_parquet({src.partition(src.habitat, h0)!r})",
        f"read_parquet({src.partition(src.elevation, h0)!r})", block_res)}""")
    n_cells = con.execute("SELECT COUNT(DISTINCT h9) FROM cells").fetchone()[0]
    log(f"h0={h0}: {n_cells} res-9 cells")
    if n_cells == 0:
        return 0
    con.execute(f"""CREATE OR REPLACE TABLE rng AS {sql.ranges_sql(
        f"read_parquet({src.partition(src.ranges, h0)!r})", 'species', block_res)}""")
    log(f"h0={h0}: {con.execute('SELECT COUNT(DISTINCT id_no) FROM rng').fetchone()[0]} species with range here")

    con.execute("CREATE OR REPLACE TABLE aoh (id_no BIGINT, h8 UBIGINT, aoh_km2 DOUBLE)")
    blocks = [b for (b,) in con.execute(
        "SELECT DISTINCT blk FROM rng WHERE blk IN (SELECT blk FROM cells) ORDER BY 1").fetchall()]
    for i, b in enumerate(blocks):
        con.execute(f"INSERT INTO aoh {sql.aoh_block_sql('cells', 'rng', 'species', 'species_habitat', b)}")
        if i % 25 == 0 or i == len(blocks) - 1:
            log(f"h0={h0}: block {i + 1}/{len(blocks)}")

    n = con.execute("SELECT COUNT(*) FROM aoh").fetchone()[0]
    if n:
        if not path.startswith("s3://"):
            os.makedirs(os.path.dirname(path), exist_ok=True)
        con.execute(f"COPY (SELECT * FROM aoh ORDER BY id_no, h8) TO '{path}' (FORMAT parquet, COMPRESSION zstd)")
        log(f"h0={h0}: wrote {n} rows to {path}")
    return n


def totals(aoh: str, out: str, con=None) -> None:
    """Global AOH per species from every partition under `aoh`."""
    con = con or connect()
    rel = f"read_parquet('{aoh.rstrip('/')}/h0=*/*.parquet')"
    con.execute(f"COPY ({sql.totals_sql(rel)} ORDER BY id_no) TO '{out}' (FORMAT parquet)")
    log("totals written to", out)


def start(aoh: str, totals_path: str, out: str, src: Sources = Sources(), cells: str | None = None,
          con=None) -> None:
    """START per res-8 cell and class, partitioned by h0 under `out`.

    `cells` optionally names a parquet with an h8 column that limits which cells are scored.
    """
    con = con or connect()
    stage_species(con, src)
    rel = f"read_parquet('{aoh.rstrip('/')}/h0=*/*.parquet', hive_partitioning = false)"
    scope = None if cells is None else f"read_parquet('{cells}')"
    q = sql.start_sql(rel, f"read_parquet('{totals_path}')", "species", scope)
    con.execute(f"""COPY ({q}) TO '{out.rstrip('/')}' (FORMAT parquet, PARTITION_BY (h0),
                    FILENAME_PATTERN 'data_{{i}}', OVERWRITE_OR_IGNORE true)""")
    log("START written to", out)
