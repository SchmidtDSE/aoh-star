# aoh-star

Area of Habitat (AOH) and the threat-abatement component of the STAR metric (START), computed on
the H3 grid from datasets already in the Boettiger lab data catalog.

## What it computes

**Area of Habitat** (Brooks et al. 2019) is a species' mapped range, kept where the land cover is
one of the species' IUCN habitats and the elevation is within its limits. This package measures it
in km² per H3 resolution-8 cell, from habitat fractions and elevation at resolution 9.

**START** (Mair et al. 2021) scores each place by how much reducing threats there would lower the
extinction risk of the species that live there:

    START_i = Σ_s 100 · W_s · AOH_s,i / AOH_s

where `W_s` is the Red List category weight (NT 1, VU 2, EN 3, CR 4; LC and DD 0), `AOH_s,i` is the
species' AOH in cell *i* and `AOH_s` its global AOH. Each species contributes `100 · W_s` in total,
spread over its habitat. The split of START by threat, and the restoration component (STARR), are
not built yet.

## Inputs

All are read directly from the catalog on NRP S3 (`aoh_star.sources.Sources`):

| input | catalog dataset |
|---|---|
| ranges | `iucn-ranges-2025` (IUCN Red List 2025, H3) |
| category, habitat codes, elevation limits | `iucn-taxonomy-2025` |
| habitat map | `lumbierres-habitat-2021` fractions (Lumbierres et al. 2021, 100 m) |
| IUCN habitat code → map class | `lumbierres-habitat-2021-crosswalk` |
| elevation | `copernicus-glo90` (mean per res-9 cell) |

Range polygons count when they are extant or probably extant (presence 1–2), native, reintroduced
or assisted colonisation (origin 1, 2, 6) and resident or breeding (seasonal 1–2), following the
`aoh` R package and Mair et al. 2021.

## Use

```bash
uv pip install git+https://github.com/SchmidtDSE/aoh-star.git

# 1. AOH, one h0 partition per call (fan out over the 122 base cells on the cluster)
aoh-star aoh 8029fffffffffff s3://<bucket>/aoh

# 2. global AOH per species, once every partition is done
aoh-star totals s3://<bucket>/aoh s3://<bucket>/aoh-totals.parquet

# 3. START per res-8 cell and class, everywhere or for a set of cells
aoh-star start s3://<bucket>/aoh s3://<bucket>/aoh-totals.parquet s3://<bucket>/start \
    [--cells region-cells.parquet]
```

START needs each species' *global* AOH, so a regional START still needs AOH for the whole range of
every species in the region. Building global AOH once and scoring regions from it is the intended
workflow.

Inside the NRP cluster, read over the internal endpoint:
`AOH_STAR_S3_ENDPOINT=rook-ceph-rgw-nautiluss3.rook AOH_STAR_S3_SSL=false`. Writes use
`AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY`, with `AOH_STAR_WRITE_ENDPOINT` and
`AOH_STAR_WRITE_SCOPE` when the output bucket is elsewhere.

The SQL builders in `aoh_star.sql` take their inputs as relation expressions, so the same
statements can be run against staged tables or straight against the catalog parquet (for example
through a DuckDB query service) to check a single block.

## Known limitations

- **Birds are missing.** The 2025 IUCN taxonomy build carries no habitat codes for birds
  (boettiger-lab/data-workflows#825), so bird AOH cannot be computed until that is fixed.
- **Marine species.** The habitat map covers land and inland water only; marine habitat codes match
  nothing, so marine species get no AOH.
- **Coarse ranges.** Ranges of large species are indexed at res 5 or 6. Every res-9 cell of a
  boundary cell counts as inside the range, which overstates AOH along the edges of large ranges.
- **Habitat suitability.** Every habitat a species lists counts; the taxonomy table does not carry
  IUCN's suitability or importance flags.
- **Missing elevation limits** mean no elevation filter.

## Licence and data terms

The code is MIT licensed. Its outputs are derived from the IUCN Red List and fall under the
[IUCN Red List Terms of Use](https://www.iucnredlist.org/terms/terms-of-use): non-commercial use,
with attribution to IUCN and to Mair et al. 2021. This is an independent scientific reproduction of a
published method, not IUCN's or IBAT's STAR product.

## References

- Brooks, T. M. et al. (2019). Measuring terrestrial Area of Habitat (AOH) and its utility for the
  IUCN Red List. *Trends in Ecology & Evolution* 34, 977–986.
- Mair, L. et al. (2021). A metric for spatially explicit contributions to science-based species
  targets. *Nature Ecology & Evolution* 5, 836–844.
- Lumbierres, M. et al. (2021). Translating habitat class to land cover to map area of habitat of
  terrestrial vertebrates. *Conservation Biology* 36, e13851.
- Hanson, J. O. (2022). aoh: An R package to create Area of Habitat data. *Journal of Open Source
  Software* 7, 4300.
