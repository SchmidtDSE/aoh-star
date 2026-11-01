"""SQL for Area of Habitat (AOH) and the START component of STAR.

Each builder returns one SQL statement. Where a statement reads an input, the input is passed as a
relation expression (a table name, or `read_parquet(...)` with filters), so the same SQL runs on
tables staged in a local DuckDB or directly against the catalog parquet.

Area of Habitat (Brooks et al. 2019) is a species' range, kept where the land cover is one of the
species' IUCN habitats and the elevation is within its limits. Here it is measured in km² per H3
resolution-8 cell, from habitat fractions and elevation at resolution 9.
"""

# STAR category weights (Mair et al. 2021). LC and DD weigh 0, so they never contribute to START.
STAR_WEIGHTS = {"NT": 1, "VU": 2, "EN": 3, "CR": 4}

# Range polygons that count towards AOH, following the `aoh` package (Hanson 2022) and Mair et al.
# 2021: extant or probably extant, native / reintroduced / assisted colonisation, resident or
# breeding season.
PRESENCE = (1, 2)
ORIGIN = (1, 2, 6)
SEASONAL = (1, 2)


def _in(values) -> str:
    return ", ".join(str(v) if isinstance(v, int) else f"'{v}'" for v in values)


def weight_case(col: str = "latest_category_code") -> str:
    return "CASE " + " ".join(f"WHEN {col} = '{k}' THEN {v}" for k, v in STAR_WEIGHTS.items()) + " ELSE 0 END"


def species_sql(taxonomy: str, categories=tuple(STAR_WEIGHTS)) -> str:
    """Species with the attributes AOH needs: one row per id_no.

    Species without habitat codes are dropped: their AOH cannot be computed (IUCN birds in the
    2025 taxonomy build have none; see boettiger-lab/data-workflows#825). Missing elevation limits
    mean no elevation filter.
    """
    return f"""
        SELECT sis_taxon_id AS id_no, lower(class) AS taxon_class, latest_category_code AS category,
               {weight_case()} AS weight, habitat_codes,
               TRY_CAST(elevation_lower_m AS DOUBLE) AS elev_lo,
               TRY_CAST(elevation_upper_m AS DOUBLE) AS elev_hi
        FROM {taxonomy}
        WHERE latest_category_code IN ({_in(categories)}) AND len(habitat_codes) > 0"""


def species_habitat_sql(species: str, crosswalk: str) -> str:
    """The habitat-map classes each species can live in: one row per (id_no, habitat_class)."""
    return f"""
        WITH u AS (SELECT id_no, unnest(habitat_codes) AS code FROM {species})
        SELECT DISTINCT u.id_no, x.habitat_class::SMALLINT AS habitat_class
        FROM u JOIN {crosswalk} x ON x.iucn_habitat_code = u.code"""


def ranges_sql(ranges: str, species: str, block_res: int) -> str:
    """Range cells of the selected species, tagged with the block (parent cell) they fall in."""
    return f"""
        SELECT DISTINCT r.id_no, r.native_res, r.h8, r.h6, r.h5,
               h3_cell_to_parent(COALESCE(r.h8, r.h6, r.h5), {block_res}) AS blk
        FROM {ranges} r
        WHERE r.presence IN ({_in(PRESENCE)}) AND r.origin IN ({_in(ORIGIN)})
          AND r.seasonal IN ({_in(SEASONAL)})
          AND r.id_no IN (SELECT id_no FROM {species})"""


def cells_sql(habitat: str, elevation: str, block_res: int) -> str:
    """Res-9 cells with their habitat fractions, area and elevation.

    Habitat class 0 or below is no data or open water outside the map; it matches no species but
    keeps its share of the cell, so fractions are of the whole cell.

    The res-6 and res-5 parents come from the elevation hex, which the catalog publishes with
    h5-h8 columns; they are computed only for cells the elevation layer does not cover.
    """
    return f"""
        WITH e AS (SELECT h9, AVG(elevation) AS elev, ANY_VALUE(h6) AS h6, ANY_VALUE(h5) AS h5
                   FROM {elevation} GROUP BY h9),
        f AS (SELECT f.*, e.elev,
                     COALESCE(e.h6, h3_cell_to_parent(f.h9, 6)) AS h6,
                     COALESCE(e.h5, h3_cell_to_parent(f.h9, 5)) AS h5
              FROM {habitat} f LEFT JOIN e USING (h9))
        SELECT f.h9, f.h8, f.h6, f.h5,
               h3_cell_to_parent(f.h5, {block_res}) AS blk,
               GREATEST(f.habitat_class, 0)::SMALLINT AS habitat_class, f.frac,
               h3_cell_area(f.h9, 'km^2') AS area_km2, f.elev
        FROM f"""


def aoh_block_sql(cells: str, ranges: str, species: str, species_habitat: str, block: int | None = None) -> str:
    """AOH in km² per (species, res-8 cell), for one block or for every row of the inputs.

    A species is present in a res-9 cell when its range covers the cell at the resolution the range
    was indexed at. Ranges indexed at res 5 or 6 therefore count every res-9 cell of a boundary
    cell, which overstates AOH along the edges of large ranges.
    """
    where = "" if block is None else f"WHERE blk = {block}"
    return f"""
        WITH c AS (SELECT * FROM {cells} {where}),
        r AS (SELECT * FROM {ranges} {where}),
        cc AS (SELECT DISTINCT h9, h8, h6, h5, elev FROM c),
        pres AS (
            SELECT cc.h9, cc.h8, cc.elev, r.id_no FROM cc JOIN r ON r.native_res = 8 AND r.h8 = cc.h8
            UNION
            SELECT cc.h9, cc.h8, cc.elev, r.id_no FROM cc JOIN r ON r.native_res = 6 AND r.h6 = cc.h6
            UNION
            SELECT cc.h9, cc.h8, cc.elev, r.id_no FROM cc JOIN r ON r.native_res = 5 AND r.h5 = cc.h5
        ),
        ok AS (
            SELECT p.h9, p.h8, p.id_no FROM pres p JOIN {species} s USING (id_no)
            WHERE (s.elev_lo IS NULL OR p.elev IS NULL OR p.elev >= s.elev_lo)
              AND (s.elev_hi IS NULL OR p.elev IS NULL OR p.elev <= s.elev_hi)
        )
        SELECT ok.id_no, ok.h8, SUM(c.frac * c.area_km2) AS aoh_km2
        FROM ok
        JOIN c ON c.h9 = ok.h9
        JOIN {species_habitat} sh ON sh.id_no = ok.id_no AND sh.habitat_class = c.habitat_class
        GROUP BY ok.id_no, ok.h8"""


def totals_sql(aoh: str) -> str:
    """Global AOH per species, the denominator of START."""
    return f"SELECT id_no, SUM(aoh_km2) AS aoh_total_km2, COUNT(*) AS n_cells FROM {aoh} GROUP BY id_no"


def start_sql(aoh: str, totals: str, species: str, cells: str | None = None) -> str:
    """START per res-8 cell and taxonomic class.

    START_i = sum over species s of 100 * W_s * AOH_s,i / AOH_s (Mair et al. 2021), so each species
    contributes 100 * W_s in total, spread over its AOH. With `cells`, only those res-8 cells
    (a relation with h8) are scored; the denominators stay global.
    """
    scope = "" if cells is None else f"SEMI JOIN {cells} k ON k.h8 = a.h8"
    return f"""
        SELECT a.h8, h3_cell_to_parent(a.h8, 0) AS h0, s.taxon_class,
               SUM(100.0 * s.weight * a.aoh_km2 / t.aoh_total_km2) AS start,
               COUNT(*) AS n_species
        FROM {aoh} a {scope}
        JOIN {totals} t USING (id_no)
        JOIN {species} s USING (id_no)
        WHERE s.weight > 0 AND t.aoh_total_km2 > 0
        GROUP BY ALL"""
