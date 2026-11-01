"""End-to-end test on a synthetic catalog written to a temporary directory."""

import math

import duckdb
import pytest

from aoh_star import build
from aoh_star.sources import Sources


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    d = tmp_path_factory.mktemp("catalog")
    con = build.connect()
    # one res-5 cell near (0, 0) and two of its res-8 children, each with all 7 res-9 children
    p5 = con.execute("SELECT h3_latlng_to_cell(0.0, 10.0, 5)").fetchone()[0]
    h8a, h8b = [r[0] for r in con.execute(
        f"SELECT unnest(h3_cell_to_children({p5}::UBIGINT, 8)) AS c ORDER BY c LIMIT 2").fetchall()]
    h0 = con.execute(f"SELECT h3_cell_to_parent({p5}::UBIGINT, 0)::BIGINT").fetchone()[0]
    con.execute(f"""CREATE TABLE h9s AS
        SELECT unnest(h3_cell_to_children({h8a}::UBIGINT, 9)) AS h9, {h8a}::UBIGINT AS h8
        UNION ALL SELECT unnest(h3_cell_to_children({h8b}::UBIGINT, 9)), {h8b}::UBIGINT""")
    high = con.execute("SELECT MIN(h9) FROM h9s WHERE h8 = ?", [h8a]).fetchone()[0]

    for name in ["hab", "dem", "rng"]:
        (d / name / f"h0={h0}").mkdir(parents=True)
    # every res-9 cell: half forest (100), half shrubland (20)
    con.execute(f"""COPY (SELECT h9, h8, {h0}::BIGINT AS h0, c::INTEGER AS habitat_class, 0.5 AS frac
                    FROM h9s, (VALUES (100), (20)) v(c))
                    TO '{d}/hab/h0={h0}/data_0.parquet'""")
    # one cell at 2000 m, the rest at 500 m
    con.execute(f"""COPY (SELECT CASE WHEN h9 = {high} THEN 2000.0 ELSE 500.0 END AS elevation, h9, h8,
                    h3_cell_to_parent(h9, 6) AS h6, h3_cell_to_parent(h9, 5) AS h5
                    FROM h9s) TO '{d}/dem/h0={h0}/data_0.parquet'""")
    # sp 1: EN forest species, 0-1000 m, range = res-8 cell h8a
    # sp 2: VU shrubland species, no elevation limits, range = the res-5 cell (all of h8a and h8b)
    # sp 3: LC (weight 0, excluded); sp 4: NT without habitat codes (excluded)
    # sp 5: CR forest species whose only range polygon is seasonal 3 (non-breeding; excluded)
    con.execute(f"""COPY (
        SELECT * FROM (VALUES
            (1, 8, {h8a}::UBIGINT, h3_cell_to_parent({h8a}::UBIGINT, 6), {p5}::UBIGINT, 1, 1, 1),
            (2, 5, NULL, NULL, {p5}::UBIGINT, 1, 1, 1),
            (3, 5, NULL, NULL, {p5}::UBIGINT, 1, 1, 1),
            (4, 5, NULL, NULL, {p5}::UBIGINT, 1, 1, 1),
            (5, 5, NULL, NULL, {p5}::UBIGINT, 1, 1, 3)
        ) t(id_no, native_res, h8, h6, h5, presence, origin, seasonal)
    ) TO '{d}/rng/h0={h0}/data_0.parquet'""")
    con.execute(f"""COPY (SELECT * FROM (VALUES
            (1, 'AMPHIBIA', 'EN', ['1.6'], '0', '1000'),
            (2, 'REPTILIA', 'VU', ['3.5'], NULL, NULL),
            (3, 'REPTILIA', 'LC', ['3.5'], NULL, NULL),
            (4, 'MAMMALIA', 'NT', []::VARCHAR[], NULL, NULL),
            (5, 'MAMMALIA', 'CR', ['1.6'], NULL, NULL)
        ) t(sis_taxon_id, class, latest_category_code, habitat_codes, elevation_lower_m, elevation_upper_m)
    ) TO '{d}/tax.parquet'""")
    con.execute(f"""COPY (SELECT * FROM (VALUES ('1.6', 100::SMALLINT), ('3.5', 20::SMALLINT)) t(iucn_habitat_code, habitat_class))
                    TO '{d}/xw.parquet'""")
    src = Sources(ranges=f"{d}/rng/h0=*/data_0.parquet", taxonomy=f"{d}/tax.parquet",
                  habitat=f"{d}/hab/h0=*/data_0.parquet", crosswalk=f"{d}/xw.parquet",
                  elevation=f"{d}/dem/h0=*/data_0.parquet")
    area = dict(con.execute("SELECT h9, h3_cell_area(h9, 'km^2') FROM h9s").fetchall())
    h8_of = dict(con.execute("SELECT h9, h8 FROM h9s").fetchall())
    return dict(dir=d, src=src, h0=h0, h8a=h8a, h8b=h8b, high=high, area=area, h8_of=h8_of)


def test_aoh_and_start(world, tmp_path):
    w = world
    out = tmp_path / "aoh"
    n = build.aoh_partition(w["h0"], str(out), w["src"])
    con = duckdb.connect()
    got = {(i, h8): v for i, h8, v in con.execute(
        f"SELECT id_no, h8, aoh_km2 FROM read_parquet('{out}/h0={w['h0']}/data_0.parquet')").fetchall()}
    assert n == len(got) == 3  # sp 1 in h8a; sp 2 in h8a and h8b
    assert build.aoh_partition(w["h0"], str(out), w["src"]) == 3  # existing partition is reused

    def expect(h8, skip=()):
        return sum(0.5 * a for h9, a in w["area"].items() if w["h8_of"][h9] == h8 and h9 not in skip)

    assert math.isclose(got[(1, w["h8a"])], expect(w["h8a"], skip={w["high"]}))  # elevation filter
    assert math.isclose(got[(2, w["h8a"])], expect(w["h8a"]))
    assert math.isclose(got[(2, w["h8b"])], expect(w["h8b"]))

    build.totals(str(out), str(tmp_path / "totals.parquet"))
    build.start(str(out), str(tmp_path / "totals.parquet"), str(tmp_path / "start"), w["src"])
    rows = con.execute(f"""SELECT taxon_class, SUM(start), SUM(n_species)
                           FROM read_parquet('{tmp_path}/start/*/*.parquet') GROUP BY 1 ORDER BY 1""").fetchall()
    # each species contributes 100 * weight in total: EN = 3, VU = 2
    assert [(c, round(s, 9)) for c, s, _ in rows] == [("amphibia", 300.0), ("reptilia", 200.0)]
