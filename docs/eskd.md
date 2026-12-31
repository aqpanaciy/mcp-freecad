# FC-24 training drafts · ESKD-0.2

**Prototype awaiting specialist review.** This is a narrow Russian-language
training example. Neither operation approves a drawing or certifies ESKD
compliance. Do not manufacture from these drafts.

Use a matching FC-24 server and GUI addon in trusted mode (RPC 21). Use
trusted, closed FCStd files and an existing destination under the configured
project roots. Both tools open and close documents in the GUI thread. The
source is never saved. Dimensions and offsets are in mm.

## Moving from 0.1

The new training profile requires a nonblank `organization` value for field 9.
The example uses a fictitious training office. Supply the actual developer for
your own exercise. Field 35 uses the supplied document revision. The template
version and draft status are outside the title block. Preserve 0.1 files and
verify them with the original pair. Use fresh IDs to regenerate with 0.2.

## Issue a draft

Call `publish_eskd_draft` with these six fields for the U1 training plate.
Use the FC-23 P3 body (150 × 90 × 12, four Ø8 holes, edge offsets 15).
The proposed tolerance, hole field, reference fit and Ra are fixed exercise
inputs. The tools do not derive fits or select finishes.

```json
{
  "source": "/project/Plate90.FCStd",
  "profile": "P3",
  "revision": "U1",
  "directory": "/project/out",
  "issue_id": "plate-01",
  "metadata": {
    "organization": "Учебное бюро",
    "designation": "УЧ.024.001",
    "name": "Пластина",
    "material": "Сталь 45 ГОСТ 1050-2013",
    "tolerance_mm": "0.2",
    "hole_field": "H7",
    "upper_mm": "0.015",
    "fit": "H7/g6",
    "ra_um": "3.2",
    "scale": "1:1",
    "sheet": 1,
    "sheets": 1
  }
}
```

For the FC-21 reference bearing assembly, select profile A3, supply its own
source, revision and fresh issue ID, and use the following metadata. The
assembly axis must be along X. Each of the four solids represents a separate
training detail without an individual drawing. The bearing is a simplified
ring. The sample designations do not identify purchased products.

```json
{
  "organization": "Учебное бюро",
  "designation": "УЧ.024.000",
  "name": "Опора",
  "scale": "4:1",
  "sheet": 1,
  "sheets": 1,
  "parts": {
    "Shaft@1": [
      "УЧ.024.011",
      "Вал"
    ],
    "Housing@1": [
      "УЧ.024.012",
      "Корпус"
    ],
    "Spacer@1": [
      "УЧ.024.013",
      "Втулка"
    ],
    "BEARING-10@1": [
      "УЧ.024.014",
      "Модель подшипника 10"
    ],
    "BEARING-10@2": [
      "УЧ.024.015",
      "Модель подшипника 11"
    ]
  }
}
```

The `parts` keys pin SKU and revision. Supply each active designation and
name. The sample includes both versions of the ring to exercise replacement.
Each position is assigned in designation order. The leader uses the same
instance ID as its specification row. A new revision needs a new draft.
See [the end-to-end example](../tests/native/eskd_cases.py).

Use 1–6 ASCII letters, digits, underscores or hyphens for the revision and
1–48 for the issue ID. Each document is sheet 1 of 1. No signatures,
approval metadata or inferred mandatory values are accepted.

## Recheck before specialist review

Call `verify_eskd_draft` with the same six arguments, including the original
metadata. The destination is the parent of `draft-<issue_id>`. A draft has
a manifest and a `drawing` directory. Assembly drafts also have a
`specification` directory. Each page contains a TechDraw FCStd, PDF,
exported SVG, template and binding record. Keep the whole directory together.

Both tools report `success` for their own operation. Even on success the
result has `ready=false`, `approval="pending"` and
`expert_review_required=true`. Inspect the PDF at actual size. The native
template property can include an absolute staging path.

| Check | Machine coverage and limits |
| --- | --- |
| Format and frame | A3 landscape 420 × 297 for drawings, A4 portrait 210 × 297 for the specification. Left margin 20, others 5. Lower right blocks 185 × 55 or 185 × 40. Form 1 on drawings and form 2 on the first specification page. See the [form matrix](eskd-forms.md). |
| Content | Compare supplied fields, measured P3 dimensions, the U1 length deviation, diameter, hole field, reference fit and top surface Ra. Other tolerance systems, threads, geometric tolerances, general roughness and multi-sheet sets are unsupported. |
| Assembly | Axial section at 4:1 with four leaders and a separate specification. No automatic classification of standard, purchased or nested items. |
| Integrity | Rebuild expected template elements, compare SVG viewport and placement, bindings, native view frames and scales, and file hashes. Hashes do not authenticate the manifest. PDF appearance, actual print size, typography, completeness and applicability remain manual checks. |

`MISSING_FIELDS` identifies required input. Supply the missing data and retry.
Review `SCALE`, `FRAME`, `POSITION`, `METADATA`, `NO_SPACE` or
`TRAINING_BRIEF` against the brief. Investigate `STALE_SOURCE`,
`DAMAGED_PACKAGE` or `DRAFT_ERROR` before handoff. Output is staged before
renaming. After a lost response or `ALREADY_EXISTS`, verify the original ID
before attempting another publication. Keep the last accepted source intact.
