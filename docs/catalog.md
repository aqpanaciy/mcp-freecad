# Local component catalogs

A schema 2 directory contains an append-only index (`manifest.json`),
one standalone FCStd per revision and any license notices. The catalog
owner publishes records locally. The MCP client can search, insert an
explicit revision and audit links. Keep the directory inside a trusted
project root and use a local filesystem supporting atomic rename.
Use the FC-20 addon and server together. The original schema 1 shaft kit
and legacy parts_library remain readable. Publish schema 2 in a separate
directory.

## Build the example

From a repository checkout in PowerShell, with FreeCADCmd on PATH and a
writable project directory in the current folder, run

```powershell
$env:FC20_OUTPUT = Join-Path $PWD 'components'
try {
    FreeCADCmd -c "import runpy; runpy.run_path('scripts/publish_catalog.py')"
} finally {
    Remove-Item Env:FC20_OUTPUT
}
```

Look for `CATALOG_PUBLISHED 16` and check the index. The generator provides
original MIT-licensed teaching models. No standard designation, load
rating, thread fit or manufacturing tolerance is claimed. Fasteners use
smooth shafts and clearance bores. Bearings are solid annular envelopes.
The sample materials have no certified grade or assigned density.

## Add a size or revision

Set `FC20_RECORDS` to an absolute path to a UTF-8 JSON array before the
same command. Unset it afterwards. With no input file the publisher adds
the built-in sample set. Supply only new keys. For example, a third washer
revision could be described by

```json
[
  {
    "family": "fastener", "kind": "washer", "size": 8, "unit": "mm",
    "sku": "WASHER-8", "revision": "3", "model": "simplified",
    "dimensions": {"outer": 18, "bore": 8.5, "length": 2},
    "material": "unspecified", "source": "Local design team",
    "terms": "Internal use only"
  }
]
```

Each field is required. The owner must have permission to publish the
source and supply the stated license notices. Use `unspecified` for
unknown material. Supply positive numeric lengths in mm. SKU and revision
are case-sensitive ASCII strings of 1–64 letters, digits, dots, underscores
or hyphens starting with a letter or digit. The two strings form the key.

| Family | Kind | Nominal size | Additional dimensions | Sample sizes |
|---|---|---|---|---|
| fastener | bolt | shaft diameter | length below head, head_height, flats | 6, 8, 10 |
| fastener | nut | mating shaft diameter | length, bore, flats | 6, 8, 10 |
| fastener | washer | mating shaft diameter | length, bore, outer | 6, 8, 10 |
| bearing | bearing | bore | length, outer | 10, 15, 20 |
| profile | square_tube | outside width | length, wall | 20, 30, 40 |

The axis is +Z, starting at Z=0, centred on X=Y=0. The bolt starts at the
head. Flats are the width across parallel hexagon sides. A matching
8 mm kit has an 8 mm shaft, an 8.2 mm nut bore and an 8.5 mm washer bore.
WASHER-8 revisions 1 and 2 have thicknesses 2 and 2.5 mm.

The publisher checks the old index and files, generates each new solid
and embeds its specification in `Component.CatalogSpec`. It adds a flat
relative `file` name and a SHA-256 digest of the saved bytes to each
record. The index is a JSON object with `schema: 2` and an `items` array.
A single writer holds `.publish.lock`. The final atomic replacement of
the index makes the new files visible together. A failed update before
replacement preserves the old index. If the process is killed, stop all
writers, check the published keys and digests before retrying and remove
a stale lock only after confirming the writer has exited. Quarantine
unreferenced files separately. Never overwrite pinned files or reuse keys.

## Search, insert and move

1. Call `search_components` with `catalog_dir` and optional exact filters
   `family`, `kind`, `size`, `unit`, `sku`, `revision`. Schema 2 results
   are sorted lexically by SKU then revision. No unit conversion is made.
   The new filters use a distinct operation so older addons reject them.
2. Check `match` for `missing`, `unique` or `ambiguous`. For example,
   `family=fastener, size=8, unit=mm, kind=washer` returns both revisions.
   Choose explicitly. Supply `doc_name`, `catalog_dir`, `sku`, `revision`
   and `sha256` to `insert_component`. Optional `position_mm` is an XYZ triple.
   The addon verifies the digest, embedded record and solid before insertion.
3. Each instance has its own ID, placement and embedded shape. Publishing
   a revision leaves existing documents unchanged. After a lost response,
   call `audit_component_links` with the document name and catalog directory
   and compare instance IDs before retrying. Audit checks source resolution.
4. Move the complete directory and document, reopen the document and audit
   using the new absolute directory. If a link is unresolved, restore the
   original bytes for its SKU, revision and hash, then repeat the audit.

The existing shaft assembly solver has its own component restrictions.
Catalog insertion does not create mechanical joints or replace an existing
part. All three tools require trusted access.
