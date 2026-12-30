"""Version handshake between the MCP server and the FreeCAD addon.

The two ship separately (pip/uvx vs. a manual copy into FreeCAD's Mod
directory), so either side can be older. The addon reports its versions via
get_rpc_status; this module turns that report into a warning the user sees.
"""

import xmlrpc.client
import re
from importlib.metadata import PackageNotFoundError, version
from typing import Any

# Must match PROTOCOL_VERSION in addon/FreeCADMCP/rpc_server/version.py.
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

try:
    __version__ = version("mcp-freecad")
except PackageNotFoundError:
    __version__ = "unknown"

_UPDATE_ADDON = (
    "Update the addon: copy addon/FreeCADMCP from the matching mcp-freecad "
    "release into FreeCAD's Mod directory and restart FreeCAD."
)
_UPDATE_SERVER = "Update the MCP server: install the matching mcp-freecad wheel from the fork."


def is_missing_method_fault(error: BaseException) -> bool:
    """True when an XML-RPC error says the addon lacks the called method.

    SimpleXMLRPCServer reports an unknown method as 'method "x" is not
    supported'. Any other Fault is a failure inside a method the addon has.
    """
    return isinstance(error, xmlrpc.client.Fault) and re.fullmatch(
        r'(?:<class \'Exception\'>:)?method "[^"\n]+" is not supported',
        str(error.faultString),
    ) is not None


def addon_version_warning(status: dict[str, Any] | None) -> str | None:
    """Return a warning when the addon does not match this server, else None.

    ``status`` is the addon's get_rpc_status reply, or None when the addon is
    too old to have that method.
    """
    server = f"mcp-freecad {__version__} (protocol {PROTOCOL_VERSION})"
    if status is None:
        return (
            f"The FreeCAD addon is older than {server}: it has no get_rpc_status. "
            f"{_UPDATE_ADDON}"
        )

    addon_protocol = status.get("protocol_version")
    if not isinstance(addon_protocol, int) or isinstance(addon_protocol, bool):
        return (
            f"The FreeCAD addon does not report a version, so it is older than "
            f"{server}. {_UPDATE_ADDON}"
        )
    if addon_protocol == PROTOCOL_VERSION:
        return None

    addon = f"FreeCAD addon {status.get('addon_version', 'unknown')} (protocol {addon_protocol})"
    fix = _UPDATE_ADDON if addon_protocol < PROTOCOL_VERSION else _UPDATE_SERVER
    return f"{addon} does not match {server}. {fix}"
