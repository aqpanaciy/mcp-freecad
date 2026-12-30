# Release a four-hole plate

The FC-14 client uses the existing trusted MCP tools and works with the current RPC 18 pair. Start FreeCAD with the addon and a permitted project root. Use the client from this checkout. See the [request schema](../examples/plates/plate.schema.json), [first request](../examples/plates/R03.json) and [width change](../examples/plates/R04.json).

## Run the two examples

From the checkout in PowerShell, with a writable directory under a configured root and FreeCADCmd available:

~~~powershell
$root = "C:/CAD/work/brackets"
New-Item -ItemType Directory -Force $root | Out-Null
$cmd = "C:/FreeCAD/bin/FreeCADCmd.exe"
uv run --locked python -m freecad_mcp.delivery examples/plates/R03.json $root --freecadcmd $cmd
uv run --locked python -m freecad_mcp.delivery examples/plates/R04.json $root --freecadcmd $cmd
uv run --locked python -m freecad_mcp.handoff $root --product BRKT-07 R03 R04
~~~

Stop on the first failure. Use --server with the absolute MCP executable if needed. The first example builds a 150 × 90 × 12 mm plate. The second opens a disposable copy of the first FCStd tree and changes W to 110 mm. Look under `products/BRKT-07/R04`. Transfer the complete product directory, including ancestors, without hidden work directories.

## Request contract

Every field is required. The JSON schema describes the structure. The client also enforces geometric constraints, filesystem boundaries and parent integrity.

| Field | Rule |
| --- | --- |
| schema, family | Exactly `plate/1` and `four-hole-plate`. Unknown versions and extra fields fail. |
| product, revision | Separate 1–64 character ASCII identifiers. Begin with a letter or digit, then use letters, digits, hyphens or underscores. Reserved device names and case collisions fail. IDs only select folders. |
| parent | JSON null for a new tree, otherwise an existing revision ID of this product with FCStd. Each revision supplies all dimensions. |
| unit, spec_mm | Unit `mm`. Positive finite L, W, T, D, E for X length, Y width, Z thickness, hole diameter and edge offset. The lower corner is at the origin. Four through holes lie at all pairs of X = E or L−E and Y = E or W−E. |
| tolerances | Positive linear_mm for lengths and volume_relative for volume. The stricter of the request and validation limits applies. FCStd caps are 0.0001 mm and 0.000001 relative, STEP caps are 0.001 mm and 0.00001 relative. |
| formats | One or both of `FCStd`, `STEP`, each at most once. A STEP-only result cannot become a parent. |

The expected volume is (LW − πD²)T and the centroid is (L/2, W/2, T/2). FreeCADCmd reopens each output before publication. FCStd also undergoes tree, solver, recompute and resize checks on a copy.

## Results and compatibility

The [release/1 manifest](../examples/plates/release.schema.json) in release.json records product, revision, family, SHA-256 per file, measured volume, centroid, bounds and hole count per format, and execution statistics. A non-null parent records its revision, manifest_sha256 and changes_mm as old/new pairs. request.json and calls.json accompany each delivery. FCStd adds model.FCStd and FCStd.json. STEP adds plate.step and step.json. No drawing or mesh is implied.

Run the handoff module offline with Python 3.12+ from an installed package or with src on PYTHONPATH. It checks every ancestor, inventory, source digest, mutation and recorded measurements against recalculated targets. It uses standard-library Python and does not launch FreeCAD. Retain the final manifest digest separately when provenance matters. An attacker able to rewrite the whole chain can replace unsigned hashes.

Old unversioned P1/P2, A1 and B1 requests and their handoff commands retain their original contracts. To migrate a legacy plate, copy its five dimensions into a new request with parent null and choose explicit formats. Keep the legacy delivery intact. Version 1 accepts no legacy parent link.

## Failures and recovery

| Failure | Action |
| --- | --- |
| Missing T | Ask for thickness in mm. There is no default. |
| Nonpositive dimension or unknown unit | Supply positive finite values in mm. |
| Edge break or touching holes | Require E > D/2 and min(L,W) − 2E > D. |
| Drawing, duplicate format or unsupported schema | Correct the request before modelling. No fallback drawing is produced. |
| Occupied revision | Repeat the identical request to verify and reuse it. Choose a new ID for different input. |
| Restricted mode or outside roots | Use an authorized trusted workspace. |
| Interrupted mutation | Inspect the live document first. With the same server and request, --resume checks the body before export and never replays the edit. Unknown outcomes and interrupted exports require investigation. Preserve the hidden work folder and use a fresh ID for a new run. |
