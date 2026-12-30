# Named parameters in FreeCAD documents

Use the trusted server and addon from the same checkout (RPC 21, or matching RPC 18–20 builds for FC-15–17). The three tools work on an open document selected by its internal name. Restricted mode blocks them on both MCP and RPC. The published FC-13 candidate uses RPC 17 and lacks these operations.

## Create and edit a table

Call `create_named_parameters` once in an existing document, even one containing other objects. This example uses a document named Fixture.

~~~json
{
  "doc_name": "Fixture",
  "definitions": {
    "Span": {"dimension": "length", "value": "15 cm", "positive": true, "source": "brief"},
    "Margin": {"dimension": "length", "value": 0},
    "Clear": {"dimension": "length", "value": "=Span - Margin"},
    "Half": {"dimension": "length", "value": "=Clear / 2"},
    "Turn": {"dimension": "angle", "value": "30 deg"}
  }
}
~~~

Call `update_named_parameters` with this batch.

~~~json
{
  "doc_name": "Fixture",
  "values": {"Span": "0.2 m", "Margin": "10 mm"},
  "add": {"Face": {"dimension": "area", "value": "=Span * Clear"}}
}
~~~

Read `get_named_parameters` with `{"doc_name":"Fixture"}`. Clear should be 190 mm, Half 95 mm and Face 38,000 mm². Each row returns a persistent ID, dimension, canonical unit, numeric value, original expression, source, dependencies, consumers and property path. A literal has an empty expression. The table ID and row IDs persist across save and reopen. A file copy inherits the IDs. Always address the intended document explicitly.

One App::VarSet named McpParameters holds the native properties and expression bindings. For example, an external FreeCAD expression can reference `McpParameters.Mcp_Span`. Use the tools to edit this managed table. Manual changes to its metadata, properties or expressions can invalidate the graph. The client must explicitly save the document.

## Dimensions and expressions

| Dimension | Numeric default and result unit | Other literal units |
| --- | --- | --- |
| length | mm | cm, m, мм, см, м |
| area | mm² | mm2, cm², m² |
| angle | deg | °, rad |
| scalar | 1 | Supply a plain number |

Quantity strings accept a decimal point or comma. For example, `15 см`, `0,15 м` and `150 мм` are equivalent. Set positive to true for a strictly positive quantity such as a thickness. A signed length may represent an offset. All numbers must be finite.

Use up to 100 names per table. Begin with an ASCII letter followed by up to 47 letters, digits or underscores. Use case-sensitive identifiers and avoid Python keywords. Expressions start with = and support parameter names, scalar numeric constants, parentheses, unary signs and + - * /. Use a decimal point inside expressions. Put units on literals in their own rows. The expression length limit is 256 characters. Calls, attributes and arbitrary Python are rejected.

Addition and subtraction require matching dimensions. Scalar multiplication and division preserve the quantity dimension. Length times length yields area. Dividing equal dimensions gives a scalar. Area divided by length yields length.

## Bind an existing plate

First create a Part Design plate with `create_part_design_plate` and dimensions L=150, W=90, T=12, D=8 and E=15 mm. Then call `create_named_parameters` in the same document.

~~~json
{
  "doc_name": "P3",
  "bind_plate": true,
  "definitions": {
    "X2": {"dimension": "length", "value": "=L-E"},
    "Y2": {"dimension": "length", "value": "=W-E"},
    "A": {"dimension": "area", "value": "=L*W"}
  }
}
~~~

Apply `{"doc_name":"P3","values":{"W":"11 cm"}}` with `update_named_parameters`. X2 stays 135 mm, Y2 moves to 95 mm and A becomes 16,500 mm². A measures the rectangular footprint before cutting holes. The returned plate snapshot includes measured hole centers and solid volume.

The five plate inputs remain in PlateParams. They keep the legacy positive length and clearance rules and their original expression grammar (plate names joined by + or -). Named quantities may read them. Plate inputs cannot depend on the new table. The legacy update tool also checks dependent named quantities.

## Atomicity and recovery

- Finish active edits and pending transactions and enable Undo before writing.
- Supply values for existing names, add for new definitions, or remove for unused names. Each name can occur in only one section. Unknown names, incompatible dimensions, missing references, dependency cycles and zero divisors fail before the transaction.
- Rename requests are rejected. The five bound plate inputs are protected. A removal checks existing consumers before applying the batch. Remove or redirect consumers first, then remove the unused name in a separate call.
- The addon resolves dependencies before their consumers, replaces obsolete bindings, recomputes FreeCAD, checks measured values and verifies the plate when bound. A successful batch uses one Undo step.
- On failure, inspect mutation_outcome. The values not_started and rolled_back indicate preflight rejection or confirmed restoration. For partial_or_unknown inspect the live document and task state before retrying. Do not replay an uncertain write automatically.
