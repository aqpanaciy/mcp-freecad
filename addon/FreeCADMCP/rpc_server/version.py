"""Addon version reported to the MCP server through get_rpc_status."""

from pathlib import Path
import xml.etree.ElementTree as ET


def _read_version() -> str:
    """Read the metadata shipped with the independently installed addon."""
    metadata = Path(__file__).resolve().parents[1] / "package.xml"
    value = ET.parse(metadata).getroot().findtext(
        "{https://wiki.freecad.org/Package_Metadata}version"
    )
    if not value or not value.strip():
        raise ValueError(f"Missing addon version in {metadata}")
    return value.strip()


__version__ = _read_version()

# Bump when the RPC contract changes in a way the MCP server must know about:
# a method or parameter is added or removed, or a response shape changes.
# Must match PROTOCOL_VERSION in src/freecad_mcp/version.py.
# Protocol 8 requires guarded reloads for externally updated documents.
# Protocol 9 adds read-only BRep measurements.
# Protocol 10 adds trusted file exchange.
# Protocol 11 adds plate parameters.
# Protocol 12 adds native Sketcher profiles.
# Protocol 13 adds Part Design bodies and edge finishes.
# Protocol 14 adds a revision-pinned component catalog.
# Protocol 15 adds native assembly operations.
# Protocol 16 adds cantilever studies.
# Protocol 17 adds revision-bound TechDraw packages.
# Protocol 18 adds document-scoped named parameters.
# Protocol 19 adds curve inputs, profile measurements and named sketch dimensions.
# Protocol 20 adds transactional Part Design features.
# Protocol 21 adds persistent geometry references and guarded Part Design selection.
PROTOCOL_VERSION = 21
