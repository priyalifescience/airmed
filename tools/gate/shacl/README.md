# DCAT-AP 3.0.1 SHACL shapes (vendored for gate G5)

These files are the official SHACL shapes of DCAT-AP 3.0.1, copied unchanged from the SEMIC repository. Gate G5 of
the Airmid Data Standard (ADS-1, section 7.2) checks `dcat.ttl` against them with pySHACL in the gate environment. The
`airmed` runtime package never reads them.

- **Repository:** https://github.com/SEMICeu/DCAT-AP (licence: CC BY 4.0, as the repository states)
- **Tag:** `3.0.1`, commit `21f43cee5d61aa29e729e2e9193fc697f7b63861`
- **Folder in the tag:** `releases/3.0.1/` (the `html/shacl/` and `shacl/` subfolders)
- **Downloaded:** 2026-12-07 from `https://raw.githubusercontent.com/SEMICeu/DCAT-AP/3.0.1/releases/3.0.1/<path>`. A
  second download on the same day gave byte-identical files.
- **Local names:** the path in the tag with `/` replaced by `_`. For example, `html/shacl/shapes.ttl` is saved as
  `html_shacl_shapes.ttl`.

| Local file | Path in the tag | Bytes | SHA-256 |
|---|---|---|---|
| `html_shacl_shapes.ttl` | `releases/3.0.1/html/shacl/shapes.ttl` | 20,619 | `7fe9815e0f32b10f5cbce74fa6ccd0290aae3ef9e5080fb84e2d8093eb984d1d` |
| `html_shacl_range.ttl` | `releases/3.0.1/html/shacl/range.ttl` | 12,490 | `24d3bfd0fa17a3d0e877c9ebb91c8174124e5038538e1bf081b2cb679ad0f1b2` |
| `html_shacl_shapes_recommended.ttl` | `releases/3.0.1/html/shacl/shapes_recommended.ttl` | 10,170 | `9afbf23f1f56d10d6839259684934137e20506a9aedce0249b619bbc593b9abd` |
| `html_shacl_mdr-vocabularies.shape.ttl` | `releases/3.0.1/html/shacl/mdr-vocabularies.shape.ttl` | 19,592 | `2362f83971766a15cc20b2b54420022dc10547dd2c483da02080847c61b4b45a` |
| `html_shacl_deprecateduris.ttl` | `releases/3.0.1/html/shacl/deprecateduris.ttl` | 4,144 | `30a20a51a487c40ab7ae04f5905f02ef28238ec5cb390e37053334d835021948` |
| `html_shacl_imports.ttl` | `releases/3.0.1/html/shacl/imports.ttl` | 1,435 | `f3754ebfeabfc4be0fc486bc898823d08d41c0d89e53681d8dd9aabe61fe449d` |
| `html_shacl_mdr_imports.ttl` | `releases/3.0.1/html/shacl/mdr_imports.ttl` | 1,622 | `c2cac2b6f65fc546b30381984734135de0b20a5e10b3a945425926340348fb02` |
| `shacl_dcat-ap-SHACL.ttl` | `releases/3.0.1/shacl/dcat-ap-SHACL.ttl` | 155,471 | `990d3e42721de6a4be8cc338a7171559f195e62dea89c0b56531356b78cc026f` |
| `shacl_ranges.ttl` | `releases/3.0.1/shacl/ranges.ttl` | 80,322 | `a6eed0fae8d0f5ca977fe2098ca12081ac60b0efe1ddce802d5c08e49505ebcc` |

Check the files before use with `sha256sum -c` (or compare with the table). Update them only on purpose: a new DCAT-AP
release goes into a new download with a new table here.

## How G5 uses them

`dcat.ttl` is validated one group at a time. The vocabularies are not loaded: `tools/dcat.py` types each vocabulary
term it uses and gives it a `skos:inScheme` and the English `skos:prefLabel` from the EU authority tables. The
`*imports.ttl` files list the ontologies and code lists that a validator may load from the network. They are kept for
reference and not used by the gate.

| Group | Files | Blocks publishing? |
|---|---|---|
| core | `html_shacl_shapes.ttl` + `html_shacl_range.ttl` (mandatory properties, cardinalities, ranges) | yes, on any `sh:Violation` |
| full | `shacl_dcat-ap-SHACL.ttl` + `shacl_ranges.ttl` (the release's combined shapes) | yes, on any `sh:Violation` |
| vocab | `html_shacl_mdr-vocabularies.shape.ttl` (controlled vocabularies) | yes, on any top-level `sh:Violation` except the known spdx:algorithm results (point 2 below) |
| recommend | `html_shacl_shapes_recommended.ttl` (recommended properties) | only on a `sh:Violation` (the file gives warnings) |
| deprec | `html_shacl_deprecateduris.ttl` (deprecated terms) | yes, on any `sh:Violation` |

`tools/gate/run_gate.py` (run by `tools/gate.sh`) implements this. It counts top-level results only (results under
`sh:detail` explain a top-level one), never fails on `sh:Warning` or `sh:Info`, also requires `dcat.jsonld` and
`dcat.ttl` to hold the same triples, and checks the SHA-256 of every file above against the table at the top before
validating. On the 1.9.0 candidate the only top-level Violations are the spdx:algorithm results of point 2; the
publisher results of point 3 are a top-level `sh:Warning` with the two Violations nested under it.

## Known problems in the 3.0.1 shapes (upstream, not in our data)

1. **Undefined property shapes.** `shacl_ranges.ttl` links 5 property shapes with `sh:property` that neither file
   defines. One example is
   `https://semiceu.github.io/DCAT-AP/releases/3.0.1#dcat:DistributionShape/653804840386e33525b3d39d205c174780be414b`.
   pySHACL then stops with "exists but is not a well-formed SHACL PropertyShape". The gate drops those `sh:property`
   links before validating. That leaves every shape that is defined unchanged.
2. **Checksum algorithm pattern.** `:ChecksumAlgorithmRestriction` in the vocabulary shapes requires the algorithm
   IRI to match `^https://spdx.org/rdf/terms`. However, DCAT-AP 3.0.1 declares the SPDX namespace as
   `http://spdx.org/rdf/terms#`, and the SPDX 2 term is `http://spdx.org/rdf/terms#checksumAlgorithm_sha256`. SEMIC
   decided to keep the SPDX 2 IRIs: see https://github.com/SEMICeu/DCAT-AP/issues/402 and
   https://github.com/SEMICeu/DCAT-AP/issues/478 (closed without changing the shape). `dcat.py` writes the SPDX 2
   IRI, so the vocabulary group reports two `sh:Violation` results per checksum: one on `spdx:algorithm` ("does not
   conform to Shape :ChecksumAlgorithmRestriction") and one for the pattern ("does not match pattern
   '^https://spdx.org/rdf/terms'"). On the 1.9.0 candidate of 7 December 2026 (282 checksums) that is 282 + 282.
   These results are expected and must not block publishing.
3. **Publisher vocabulary.** The vocabulary shapes ask for publishers from the EU corporate-body table. That table
   lists EU institutions and bodies only, and Priya Life Science is not one of them. For each node that names it as
   `dct:publisher` (the catalogue and every dataset: 95 on the 1.9.0 candidate) the group reports one `sh:Warning` on
   `dct:publisher` and two `sh:Violation` results on `skos:inScheme` of `<https://priyalifescience.com/#organization>`
   ("Less than 1 values on ...->skos:inScheme" and "does not contain a value in the set"): 95 Warnings and 190
   Violations. These are expected too (the organisation is in no EU table, so it has no scheme to name).

Expected vocabulary-group results on the 1.9.0 candidate, all from points 2 and 3: 754 `sh:Violation` (282 + 282 +
95 + 95) and 95 `sh:Warning`. Any other result in that group is new and worth a look.
