# Model-bound TechDraw sheets

Use a matched FC-23 server and GUI addon in trusted mode (RPC 21). Both
operations open local FCStd files, recompute in the GUI thread and close the
documents they open. Save and close the inputs first. All paths must be
absolute and inside configured project roots. Only open trusted files.

## Publish and refresh

Call `publish_model_sheet` with an existing parent directory and a fresh ID.

```json
{
  "source": "/project/plate90.FCStd",
  "profile": "P3",
  "revision": "R1",
  "directory": "/project/out",
  "issue_id": "plate-r1",
  "paper": "A3",
  "main_view": "Front"
}
```

This creates `/project/out/sheet-plate-r1` with a TechDraw FCStd, PDF,
SVG, template, measured `bindings.json` and SHA-256 manifest. The page embeds
the bindings and template. FreeCAD may retain the original staging path
in the template property. Keep the supplied template if editing a copy.

After saving a new source revision, publish again with a fresh ID.

```json
{
  "source": "/project/plate110.FCStd",
  "profile": "P3",
  "revision": "R2",
  "directory": "/project/out",
  "issue_id": "plate-r2",
  "paper": "A3",
  "previous": "/project/out/sheet-plate-r1"
}
```

`previous` preserves the main view when `main_view` is omitted or `Auto`.
Specify paper and optional scale on each issue. Omitting `previous` starts
a new series without checking prior anchors. A sheet contains projected shape
copies and measured SVG annotations. Changes propagate on explicit reissue.
Editing the source or a projection does not live-update the annotation layer.

| Profile | Supported model and output |
| --- | --- |
| P3 | Origin-aligned rectangular Body with four equal Z through holes, one per quadrant. Overall length, width, thickness, diameter and XY centres in mm. At 15 mm edge offsets a width change from 90 to 110 moves H2 and H4 from Y=75 to Y=95. |
| P5 | Centred flange with a bore and six equal holes. Section A-A cuts Y=0 along the central diameter, looking toward +Y. Hatching covers four rectangular material regions. |
| P6 | Five-hole bracket with equal vertical holes. The table reports bounding dimensions and diameter. |
| A3 | FC-21 X-axis bearing assembly with four distinct items. Leaders map instance IDs to numbered BOM rows. Hidden edges show internal components. |

Landscape A4 (default) and A3 have an 8 mm border and a 23 mm title band.
The profile and paper names are independent. Auto selects the largest projected
bounding rectangle for parts and Front for the assembly. Overrides are Top,
Front or Right (P5 only Top or Front). Scale is paper length divided by model
length. Supported ratios are 4, 2, 1, 0.5, 0.25, 0.2 and 0.1, subject to fit.
Inspect the exported layout before manufacturing. These templates target the
reference models and do not certify drafting standards.

## Verification and recovery

Call `verify_model_sheet` with the same five required fields
(`source`, `profile`, `revision`, `directory`, `issue_id`). It checks files,
remeasures the closed source and compares the embedded bindings, view frames,
positions and scales. A successful response includes `ready=true`, the package
path and `sheet`. Revision labels are caller supplied. The file hash pins the
actual source bytes. Hashes detect changes but do not authenticate a manifest.

* Use 1–48 letters, digits, underscores or hyphens for the issue ID. Revision
  labels allow the same characters and dots, up to 24 ASCII characters.
* `LOST_REFERENCE` blocks publication. Restore missing geometry. If the P3
  offsets changed, review each measured replacement and the source digest.
  Only after approval repeat the call with the returned `candidate` object as
  `confirm`. The addon measures again. Quadrant and offsets define identity,
  so geometrically identical replacements are indistinguishable.
* For `NO_SPACE`, follow the fit suggestion or change paper. Very small
  scales may leave too little room for identifiers.
* For `STALE_SOURCE`, `DAMAGED_PACKAGE` or `SHEET_ERROR`, resolve the mismatch
  before handoff. Preserve the last accepted package.
* On a timeout, lost response or `ALREADY_EXISTS`, verify the original ID
  before another attempt. The addon stages files and renames the directory
  only after successful export. Never distribute a draft directory.
