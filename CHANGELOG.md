# Release notes

## 1.0.0-rc.1 — candidate for testing

- The aqpanaciy fork uses the Python distribution and command `mcp-freecad`
  (version `1.0.0rc1`). The upstream package and command were `freecad-mcp`.
  Install in a separate environment. Registry ID `io.github.aqpanaciy/mcp-freecad`
  is metadata for this candidate. No registry availability is implied.
- The Python module `freecad_mcp`, manual addon folder `FreeCADMCP`,
  settings file, workbench class and protocol 17 remain unchanged.
  The MCP server identifies itself as `mcp-freecad`. Existing client aliases can stay.
- [Paired installation and recovery](docs/release.md) for a manual Windows
  profile. Reconfigure the client with the printed command after each switch.
- [Tool contracts](docs/contracts.md) are checked against discovery.
  The FC-12 inventory stays at 57 trusted and 13 restricted tools.
- Stable release is pending independent user acceptance. The candidate does
  not generalize the fixed engineering examples.

## 0.1.35 — fork baseline

[FC-01 through FC-12](README.md#what-you-can-do) include the editable plate,
independent geometry validation, revisioned components, coaxial assembly,
beam study, drawing packages and offline handoff checks. Use commit
`b9153b8` or documentation revision `49ee9b4` to identify this baseline
because upstream also used this number.
