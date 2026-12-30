# FreeCAD MCP roadmap

[README](README.md) · [Issues](https://github.com/aqpanaciy/mcp-freecad/issues) · [CI](https://github.com/aqpanaciy/mcp-freecad/actions/workflows/test.yml)

Our goal is to let an engineer describe a part, review the agent's assumptions,
edit the resulting FreeCAD model and independently check the delivered files.
The engineer decides whether the design is fit for use.

**FC-01 through FC-22 are complete** on `aqpanaciy`. FC-23 starts the
drawing and DXF cycle. After FC-27, a dedicated [CAE track](#cae-track)
will extend simulation alongside the CAD and documentation work.

The version numbers below are planning targets for this fork. They carry no
release dates. FC numbers identify work items and are independent of the
package version and RPC protocol. Follow the linked issues for implementation
evidence. Future milestones are proposals until their scope is agreed.

## Version overview

| Target | Milestones | User outcome | Status |
| --- | --- | --- | --- |
| [Current branch](#current-branch) | FC-01–12 | Build, revise and check reference models through MCP | Validated |
| [1.0](#10-installation-and-recovery) | FC-13 | Install and upgrade a matched server and addon | Validated |
| [1.1](#11-parameters-and-sketches) | FC-14–16 | Use dimensions and expressions from a new brief | Validated |
| [1.2](#12-editable-parts-and-geometry-checks) | FC-17–19 | Build different part families and verify the resulting solids | Validated |
| [1.3](#13-components-and-assemblies) | FC-20–21 | Assemble catalog and custom parts, then check fit and BOM | Validated |
| [1.4](#14-structural-analysis) | FC-22 | Run a reproducible linear static study on a selected part | Validated |
| [1.5](#15-drawings-and-dxf-exchange) | FC-23–25 | Produce drawings and DXF tied to a specific model revision | Next |
| [2.0](#20-engineering-briefs) | FC-26–27 | Turn a text brief into a reviewed, independently verifiable delivery | Planned |
| [2.1–2.3](#cae-track) | CAE-01–03 | Edit native FEM studies and extend CalculiX analysis | Proposed |
| [2.4–2.6](#cae-track) | CAE-04–06 | Study electromagnetic fields and flow, then compare results in ParaView | Proposed |
| [2.7–3.0](#cae-track) | CAE-07–08 | Transfer loads between solvers and evaluate design variants | Proposed |
| [2.x and 3.x](#longer-term-research) | To be scoped | Explore design variants, collaboration and manufacturing | Research |

## Current branch

[FC-22](https://github.com/aqpanaciy/mcp-freecad/issues/22) added
[single-solid linear static studies](docs/static-study.md) in
[b78d8b5](https://github.com/aqpanaciy/mcp-freecad/commit/b78d8b5dc982136936de29963420be8141f1bc42)
([CI](https://github.com/aqpanaciy/mcp-freecad/actions/runs/52795628339)).
The CAE baseline includes B1 bending, B2 axial tension and P6 bracket
extension. The status column tracks milestone acceptance on the branch.
Package releases are tracked separately.

### First-cycle reference jobs

[FC-12](https://github.com/aqpanaciy/mcp-freecad/issues/12) completed the
first development cycle at [b9153b8](https://github.com/aqpanaciy/mcp-freecad/commit/b9153b80783d2f365941f30f342c02fb930bd272).
The [README](README.md#what-you-can-do) lists the tools and limitations for
each milestone. The [CI run](https://github.com/aqpanaciy/mcp-freecad/actions/runs/52331850859)
covers Python, MCP SDK compatibility and two FreeCAD versions on Windows.
Separate GUI and handoff tests exercised four reference jobs.

| Reference | What it demonstrates | Remaining limit |
| --- | --- | --- |
| P1 and P2 | Editable plate, parameter update on a copy, independent FCStd and STEP checks, STL, drawings and DXF | Fixed inputs in the delivery client and sheet templates |
| A1 | Shaft, bushing and two washers with joints, clearance checks and a three-row BOM | A specific coaxial assembly |
| B1 | CalculiX cantilever with refinement, reaction and load scaling checks | A separate benchmark, independent of the plate and assembly |

The current client takes structured input. One successful paraphrase handled
by an agent gives an example of the workflow. Broader claims about language
understanding require a held-out evaluation.

## 1.0 Installation and recovery

**FC-13** — Give the fork consistent package and registry metadata, installation
instructions, a compatibility matrix and a documented update and rollback
procedure. Document all tools, access modes, client configuration and RPC
diagnostics. Retain upstream attribution and document how to identify each build.

**Release check.** A new user installs the 1.0.0 release candidate on a clean
profile, runs a reference job, upgrades and rolls back without losing settings
or documents. Publish checksums, tested configurations, known limitations and
the results of an independent installation test before stable 1.0.

## 1.1 Parameters and sketches

- **FC-14** — Separate reference data from the job schema. Accept user-defined
  revision IDs, dimensions, units and tolerances. Keep P1 and P2 as regression tests.
- **FC-15** — Support named parameters, tables, expressions, cycle detection
  and atomic updates across dependent values.
- **FC-16** — Extend Sketcher with arcs, ellipses and splines. Explain missing,
  redundant and conflicting constraints.

**Release check.** Build a 150 × 90 × 12 mm plate with four Ø8 mm through
holes and 15 mm edge offsets. Change the width in a second revision and verify
the hole centers, FCStd, STEP and preservation of the first revision. Repeat
with dimensions selected by a reviewer after the build, without changing code.
General drawing layouts follow in 1.5.

## 1.2 Editable parts and geometry checks

- **FC-17** — Expose reusable Part Design operations. Start with Pad, Pocket,
  Revolution, Groove and Hole. Extend to edge finishes, patterns, mirrors,
  shells, lofts and sweeps.
- **FC-18** — Preserve geometric references across rebuilds. When a face or
  edge becomes ambiguous, stop dependent operations and show the candidates.
- **FC-19** — Check user-defined requirements for dimensions, axes, holes,
  volumes, solid counts and tolerances. Assess FCStd construction history and
  STEP geometry separately.

**Release check.** Rebuild a stepped shaft, a flange and a bracket after
changing their base dimensions. Detect deliberately misplaced axes and
incorrect diameters. Report any unsupported check explicitly.

## 1.3 Components and assemblies

- **FC-20** — Expand the catalog to fasteners, bearings and profiles with
  source, license, dimensions, units, revision and digest for each component.
- **FC-21** — Add spatial placement, fixed, revolute and sliding joints,
  subassemblies, component replacement and degrees-of-freedom checks.
  Reconcile the BOM with actual instances.

**Release check.** Move a bolted joint and a bearing assembly to a different
directory. Replace a component and recompute clearances and BOM. Detect an
intentional collision and a conflicting joint. Preserve the accepted revision
when a replacement fails.

## 1.4 Structural analysis

**FC-22** — Define materials, supports, loads and mesh settings for a selected
solid. Record units, solver version, model revision and inputs. Report convergence,
reaction balance and reasons a result may be unreliable. Start with linear
static analysis of individual parts. Contact and nonlinear cases need separate
validation.

**Release check.** Retain B1, add a second analytical case and compare a
bracket with an independent reference. Set tolerances before running the study
and mark previous results stale after geometry changes.

## 1.5 Drawings and DXF exchange

- **FC-23** — Automate view selection, scale, layout, associative dimensions,
  sections and callouts. Detect references lost during a revision.
- **FC-24** — Implement a reviewed subset of ESKD engineering drawing requirements.
  Document the standards editions, scope and exceptions for each template.
- **FC-25** — Agree on units, layers, coordinates and revision identifiers with
  [mcp-dxf](https://github.com/aqpanaciy/mcp-dxf). Keep FreeCAD as the 3D source
  and reconcile edited DXF outlines with the originating model.

**Release check.** Issue two revisions each of a part and an assembly. Read the
DXF independently, inspect dimensions and layers in LibreCAD, review the PDF
and compare BOM rows. Reject a package containing a drawing from the wrong revision.

## 2.0 Engineering briefs

- **FC-26** — Convert text into structured requirements. Present assumptions,
  ask for missing values and agree on a plan before changing the model.
  Record operations and confirm state before resuming after process or GUI restarts.
- **FC-27** — Evaluate the agent on previously unseen briefs. Include ambiguous
  and conflicting requests, unavailable tools, interrupted connections and
  damaged outputs. Compare agent versions on the same cases.

**Release check.** Pilot a bearing assembly and a screw mechanism, then use a
single-stage cylindrical gearbox as the integration example. Evaluate design,
analysis, documentation and recovery separately. Require engineering review
of critical decisions and suitability for use.

### Proposed evaluation targets

Freeze the evaluation protocol and thresholds after the pilots and before
the final trials. These targets apply to the future 2.0 evaluation.

| Measure | Target |
| --- | --- |
| Coverage | At least 100 independent briefs, 10 part families and 5 assemblies |
| Task completion | At least 90% of complete, in-scope briefs pass independent checks without manual model edits |
| Critical defects | Zero false acceptances on a predefined set of critical defects |
| Recovery | Every injected failure preserves the previous accepted revision and prevents publication of incomplete work |
| Reproducibility | Every accepted delivery includes inputs, versions, logs, measurements and a verifiable manifest. All mandatory typed operations use MCP |
| Platform support | Publish tested Windows and Linux configurations with exact FreeCAD, Python and MCP SDK versions |

Track clarifications, justified refusals and manual interventions separately.
Retain failed attempts in the agreed sample. Record elapsed time, MCP calls and
retries alongside success rates.

## CAE track

Computer-aided engineering (CAE) becomes a separate development track after
[FC-27](#20-engineering-briefs). The proposed CAE identifiers give simulation
work its own backlog and acceptance tests. Version targets refer to FreeCAD
MCP. Each solver integration can be installed and tested independently.
Users should be able to keep modelling when a solver is unavailable.

| Target | Milestone | What an engineer can do | Release check |
| --- | --- | --- | --- |
| 2.1 | **CAE-01 · Native FreeCAD FEM** | Create an editable FEM analysis through MCP, choose a bundled or external CalculiX and Gmsh, inspect mesh quality and reopen results in FreeCAD. | Reopen B1, B2 and P6 in a fresh GUI, edit a load and solve again. Compare imported fields with raw solver files. Reject missing executables and unreadable results. |
| 2.2 | **CAE-02 · Vibration, stability and heat** | Use CalculiX to find natural frequencies, mode shapes and linear buckling loads. Run steady and transient heat transfer and apply temperatures as structural loads. | Compare beam frequencies, Euler column buckling, slab temperatures and restrained thermal expansion with analytical solutions. Check time-step sensitivity and heat balance. |
| 2.3 | **CAE-03 · Nonlinear mechanics and assemblies** | Define contact pairs, friction and bolt preload. Model large displacements, plasticity and transient mechanical loads. | Check a loaded bolted joint, a tensile coupon with unloading and a transient oscillator. Verify reactions, contact penetration and energy balance. Reject incomplete load steps. |
| 2.4 | **CAE-04 · Electromagnetics with Elmer** | Define conductors, coils, dielectric regions and an exterior domain. Compute electrostatic and magnetostatic fields, eddy currents and Joule heating. | Compare a capacitor and a long solenoid with analytical references. Refine the skin-depth mesh and reconcile electrical losses with integrated heat input. |
| 2.5 | **CAE-05 · Fluid flow with OpenFOAM** | Extract an internal fluid volume or build an external air domain. Set inlet, outlet, wall and far-field conditions. Evaluate pressure drop, lift, drag and cooling. | Reproduce laminar pipe flow, a published airfoil case and a heated duct. Check mass and energy balances, near-wall resolution and sensitivity to domain size. |
| 2.6 | **CAE-06 · Results with VTK and ParaView** | Compare revisions using field maps, sections, probes, time histories and animations. Export reproducible views with units, scales and deformation factors. | Rebuild a report from archived solver files on another workstation. Match probe values to an independent reader and reject mixed revisions or incompatible units. |
| 2.7 | **CAE-07 · Coupled studies** | Map OpenFOAM pressures to CalculiX and Elmer losses to a thermal study. Start with one-way transfer across different meshes and record coordinate transforms. | Check resultant force and moment on a loaded blade and total power in a heated conductor before and after transfer. Stop on unmapped regions or stale source fields. |
| 3.0 | **CAE-08 · Design evaluation** | Compare parameterized variants against mass, stiffness, temperature and flow requirements. Present trade-offs and retain the accepted design until an engineer approves a change. | Rebuild a selected variant from its parameters, remesh it and independently repeat every required analysis. Include an infeasible variant and verify that it cannot be accepted. |

### Evidence required for each CAE milestone

- **Before solving**, record the model revision and digest, material data,
  units, coordinate frames, selected regions, boundary conditions, mesh rules,
  quantities of interest, reference sources and numerical tolerances.
- **During a run**, expose typed MCP operations for validation, launch,
  progress, cancellation and recovery by run ID. Keep executable selection
  in trusted configuration. Record the solver build, inputs and logs.
- **Before accepting results**, check convergence and the relevant physical
  balances. Compare raw fields with an independent calculation or benchmark.
  A completed process alone cannot establish that a study is usable.
- **After a change**, flag affected results and downstream reports as stale.
  Preserve the previous accepted package. Exercise cancellation, interrupted
  connections and failed imports on each supported platform.

### Candidate specialist solvers

These remain research options until a benchmark demonstrates a need beyond
the planned integrations. Each experiment has a separate decision point.

| Earliest evaluation | Candidate | First comparison |
| --- | --- | --- |
| 2.4 | FEMM | Compare a 2D magnetic circuit with the equivalent Elmer model, including flux across the air gap. |
| 2.5 | SU2 | Compare airfoil lift and drag with the same reference data, flow conditions and coefficient conventions used for OpenFOAM. |
| 2.6 | openEMS | Evaluate a full-wave antenna model against published resonance and reflection data. Check sensitivity to mesh and absorbing boundaries. |
| 3.x | Two-way coupling | Repeat a flexible-wing benchmark with pressure and displacement feedback. Check interface work and convergence across coupling iterations. |

## Longer-term research

These experiments will inform later release decisions. Each needs a useful
result on a small example before it becomes a scheduled feature.

| Horizon | Question | First experiment |
| --- | --- | --- |
| 2.x | Can one design support multiple sizes? | Generate three variants and compare mass, envelope, BOM and constraint violations |
| 2.x | Which artifacts need review after a change? | Replace a part in a nested assembly and identify affected drawings, BOMs and studies |
| 2.x | Can motion expose hidden collisions? | Find interference at an intermediate position of a screw mechanism |
| 2.x | Can revision history survive external collaboration? | Test concurrent edits and revision conflicts with one PDM or PLM system |
| 3.x | Can we flag manufacturing problems early? | Compare automated findings with a manufacturing engineer's review for one process |
| 3.x | Can we improve a design under competing requirements? | Compare bracket mass, stiffness and envelope, then independently verify the selected design |
| 3.x | Can an approved model reach CAM intact? | Transfer one revision and inspect a simulation. Machine operation requires separate specialist approval |

## Maintaining this roadmap

Update this file when a milestone is accepted, a feature moves or priorities
change. Link completed work to its issue, tested commit and evidence. Keep
one near-term milestone visible and move unproven ideas to research.
[Open an issue](https://github.com/aqpanaciy/mcp-freecad/issues/new) with a
user scenario, expected result, dependencies, test case and failure condition
to propose a change.

For every release, check both access modes, RPC compatibility, migration and
rollback. Preserve the regression models and explain any changes to tolerances.
Expand native and GUI automation, publish remaining manual checks and review
upstream changes before integrating them.
