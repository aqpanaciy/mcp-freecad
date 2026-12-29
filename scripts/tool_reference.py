"""Generate and check the tool index from real MCP discovery in both modes."""

import argparse
import asyncio
import shutil
import sys
import sysconfig
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[1]


async def discover(restricted: bool) -> dict:
    cli = shutil.which("mcp-freecad", path=sysconfig.get_path("scripts"))
    if not cli:
        raise RuntimeError("Run with the installed mcp-freecad environment")
    params = StdioServerParameters(
        command=cli, args=[], env={"FREECAD_MCP_RESTRICTED": str(int(restricted))}
    )
    async with stdio_client(params) as io, ClientSession(*io) as client:
        await client.initialize()
        result = {}
        for tool in (await client.list_tools()).tools:
            info = tool.model_dump(by_alias=True)
            schema = info["inputSchema"]
            result[tool.name] = (
                schema.get("required", []),
                list(schema["properties"]),
                tool.description,
            )
        return result


async def generate() -> str:
    all_tools = await discover(False)
    limited = await discover(True)
    if (len(all_tools), len(limited)) != (57, 13) or not limited.keys() <= all_tools.keys():
        raise ValueError("Check the release inventory before changing the baseline")
    for name in limited:
        if limited[name][:2] != all_tools[name][:2]:
            raise ValueError(f"Restricted signature differs: {name}")
    lines = ["| Tool | Mode | Required | Optional |", "|---|---|---|---|"]
    for name, (required, keys, _) in sorted(all_tools.items()):
        mode = "Both" if name in limited else "Trusted"
        optional = [k for k in keys if k not in required]
        lines.append(
            f"| `{name}` | {mode} | {', '.join(required) or '—'} | {', '.join(optional) or '—'} |"
        )
    return "\n".join(lines)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    path = ROOT / "docs/contracts.md"
    before, _, after = path.read_text(encoding="utf-8").split("<!-- discovery -->")
    result = (
        before
        + "<!-- discovery -->\n\n"
        + asyncio.run(generate())
        + "\n\n<!-- discovery -->"
        + after
    )
    if args.check:
        if result != path.read_text(encoding="utf-8"):
            sys.exit("Tool discovery differs from docs/contracts.md")
    else:
        path.write_bytes(result.encode("utf-8"))
