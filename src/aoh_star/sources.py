"""Locations of the catalog datasets the AOH and START builds read.

Every input is an H3-indexed parquet already published in the Boettiger lab catalog on NRP S3.
The paths are the `href`s of the STAC assets, with `s3://` in place of the public HTTPS prefix.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Sources:
    # IUCN Red List 2025 range maps, one row per (species range polygon, H3 cell). Small ranges are
    # indexed at res 8, larger ones at res 6 or res 5 (column `native_res`).
    ranges: str = "s3://public-iucn/iucn-ranges-2025/hex/h0=*/data_0.parquet"
    # IUCN Red List 2025 taxonomy and assessments: category, habitat codes, elevation limits.
    taxonomy: str = "s3://public-iucn/taxonomy/iucn-taxonomy.parquet"
    # Lumbierres et al. 2021 habitat map (100 m) as the fraction of each res-9 cell in each class.
    habitat: str = "s3://public-iucn/lumbierres-habitat-2021/fractions/hex/h0=*/data_0.parquet"
    # IUCN habitat code -> Lumbierres habitat class.
    crosswalk: str = "s3://public-iucn/lumbierres-habitat-2021/crosswalk.parquet"
    # Copernicus GLO-90 elevation, mean per res-9 cell.
    elevation: str = "s3://public-dem/copernicus-glo90/hex/h0=*/data_0.parquet"

    def partition(self, path: str, h0: int) -> str:
        """The single h0 partition of a hive-partitioned path."""
        return path.replace("h0=*", f"h0={h0}")
