# FC-24 form matrix · ESKD-0.2

This is a proposed training profile for the [U1 exercise](eskd.md).
Technical review covers the layout checks below. Specialist acceptance
of the matrix, document type, content and full-size output is pending.
The profile has no production approval.

References are GOST R 2.104-2023 (G), section 5, table 1 and mandatory
Annex B, and GOST R 2.106-2019 (T), mandatory Annex A. The numbering
belongs to two different standards. The first specification sheet uses
T form 1 for the table and G form 2 for the title block. Dimensions are
in paper millimetres. Coordinates start at the upper left.

| ID | Source | Expected geometry and contents |
| --- | --- | --- |
| F | G B.1, B.2, B.5 | P3 and A3 drawings on 420 × 297, specification on 210 × 297. Frame margins 20 left and 5 elsewhere. Title block ends at the lower right frame corner. |
| F1 | G fields 10–18 | Left 65. Change columns 7 / 10 / 23 / 15 / 10 and rows at 5. Below, personnel columns 17 / 23 / 15 / 10, six rows for drawings and five for text. |
| F2 | G form 1 | Origin (230, 237), size 185 × 55. Designation 110 and version 10. Name and material cells 70 × 25 and 70 × 15. Stage, mass and scale widths 15 / 17 / 18 with header and value heights 5 / 15. Sheet cells 20 / 30 × 5. Developer 50 × 15. |
| F3 | G form 2 | Origin (20, 252), size 185 × 40. Same designation band. Name 70 × 25. Stage and sheet widths 15 / 15 / 20 with two tiers of 5. Developer 50 × 15. |
| F4 | G B.1–B.2, B.6–B.8 | Side register 19–23, widths 5 and 7, heights from bottom 25 / 35 / 25 / 25 / 35. Field 26 only on drawings, 70 × 14, rotated 180 degrees. Fields 31 and 32 below the frame. |
| M | G 5.7, table 1 | Require organization in field 9. Use the supplied document revision in field 35. Keep the exercise notice and template version in the margin. Keep unsigned cells empty. |
| S1 | T form 1 | Widths 6 / 6 / 8 / 70 / 63 / 10 / 22, header 15, 29 rows at 8. Vertical headings for format, zone, position and quantity. Centre the two long headings and split the note heading over two lines. |
| V | FC-24 checks | Reconstruct the expected template, compare SVG attributes and text, validate native frames and scale, reject changed headers, missing fields, displaced lines and hidden layers. |

The developer maintains [fixed-coordinate tests](../tests/test_eskd.py)
and [GUI defect cases](../tests/native/eskd_cases.py). SVG template checks
use exact coordinates. Native view position tolerance is 0.00001 mm.
The local PDF media size check allows 0.3 mm for point rounding. These
are test thresholds. A specialist must review visible text, line weights,
font choice, the physical print margins at 100%, and the training assumptions.

This single-sheet exercise omits conditional fields 24, 25, 27–30, 33 and
34 under G B.6. Mass, stage, archive data, change details, signatures and
dates are not supplied. Their cells remain blank. Subsequent sheets
(G form 2a and T form 1a), automatic sign-off and full standards compliance
are outside this exercise. Reassess the omissions for the intended medium.
