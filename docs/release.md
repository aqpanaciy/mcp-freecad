# Install, upgrade and recover the FC-13 candidate

**Candidate scope.** Windows, manual addon installation in a writable local
profile, FreeCAD 26.3 or 1.1.4 with FreeCADCmd, Python 3.12+ and uv on PATH.
Run from the root of a trusted candidate checkout. PowerShell examples use
`python` for the external Python interpreter. uv installs Python 3.12 and
wheel dependencies as needed. Internet access or a populated cache is required.
Keep paths short on Windows.

Use a disposable copy of your profile and your models for acceptance.
Close FreeCAD and the MCP client using that profile before each change.
The helper manages one addon folder and keeps separate server environments
in the profile. It does not update the MCP client configuration or stop
processes. Do not mix it with an Addon Manager install or another checkout
in the same profile. For a different workflow see [source setup](../README.md#quick-start).

## 1. Verify the release

Obtain the wheel, source tarball, addon ZIP and release.json in one directory.
Get the expected SHA-256 of release.json from the maintainer independently of
the files. Use the scripts from the matching trusted checkout. Checking a digest
from the same untrusted download alone cannot establish provenance.

```powershell
$release = 'C:/cad/rc1'
$sha = 'REPLACE_WITH_64_HEX_DIGITS'
python scripts/release.py $release --verify $sha
```

All commands must exit with code zero before proceeding. Check the commit
and the three hashes. A mismatch requires a fresh copy. The installer repeats
verification before staging. Keep the bundle read-only during installation.

## 2. Install a pair

Find the profile with `FreeCAD.getUserAppDataDir()` in the FreeCAD console.
Use the directory **above** Mod. For an isolated trial create an empty
directory and set `FREECAD_USER_HOME` to it in the shell launching FreeCAD.
Verify the actual profile path before proceeding.

```powershell
$profileDir = 'C:/cad/trial'
$bin = 'C:/FreeCAD/bin'
New-Item -ItemType Directory -Force $profileDir | Out-Null
$env:FREECAD_USER_HOME = $profileDir
python scripts/pair.py $profileDir install $release $sha
python scripts/pair.py $profileDir status
```

For a **first migration** from the fork's manual 0.1.35 installation, use
this install command instead, keeping the previous executable and environment
available for rollback. Back up the entire profile and client configuration first.

```powershell
python scripts/pair.py $profileDir install $release $sha --previous-server 'C:/cad/old/Scripts/freecad-mcp.exe'
```

The previous command must report `freecad-mcp 0.1.35`. Confirm that this is
the FC-12 fork before use. The installer verifies the executable, installed fork modules against the wheel, addon files
and reported versions. It creates a versioned server directory, saves the
old addon outside Mod, and switches the active record after the new addon
passes verification. Settings, token and project files are outside the switch.
Keep the entire `.mcp-freecad` directory, including old environments.

## 3. Check the pair and issue P1

1. Read the absolute `command` path from status. For the new release its
   version must be `mcp-freecad 1.0.0rc1`. Copy the path into the
   [client configuration](../README.md#3-connect-an-mcp-client) in place of
   `uv`. Remove the uv arguments up to and including `mcp-freecad`.
   Keep the host, FreeCADCmd and token settings. Avoid enabling two entries.
2. Follow [local access](../README.md#2-configure-local-access). Use a new
   existing directory under your configured root for each P1. Start FreeCAD
   from the same shell with `& "$bin/FreeCAD.exe"`. Start RPC manually,
   enable Auto-Start Server and restart FreeCAD to check it again.
3. Restart the client. Call `get_rpc_status` and `list_documents`. Check
   addon version, protocol 17 for the FC-13 candidate (18 on FC-15, 19 on FC-16, 20 on FC-17, 21 on FC-18), ready GUI, trusted mode, authentication,
   loopback only and the exact roots. The protocol alone cannot distinguish
   all fork builds. Verify the commit in the installed pair. For restricted trials use the
   [two-sided configuration](restricted-mode.md), expect 13 tools and switch
   back to trusted mode before P1.
4. Either run the [P1 request through your agent](../README.md#engineering-examples)
   or save the P1 JSON from that section as P1.json and run the installed
   delivery client from the same shell. Provide the token via the environment.

```powershell
$pair = python scripts/pair.py $profileDir status | ConvertFrom-Json
$python = Join-Path (Split-Path $pair.command) python.exe
$job = 'C:/CAD/work/job-01'
New-Item -ItemType Directory $job | Out-Null
& $python -m freecad_mcp.delivery P1.json $job --server $pair.command --freecadcmd "$bin/FreeCADCmd.exe"
& $python -m freecad_mcp.handoff $job P1
```

Expect a single solid of about 29434.51 mm³, mass 231.06 g at 7850 kg/m³,
a P1 folder and `accepted`. Reopen P1/model.FCStd in FreeCAD and close
without saving edits. Preserve its hash for the upgrade trial.

## 4. Update and roll back

Repeat the install command with the next bundle and its independent manifest
digest. Repeat once with identical inputs to check idempotence. Only one
Mod/FreeCADMCP should exist. Switch your client's command to the reported
path, restart and repeat the checks. Close both applications before reverting.

```powershell
python scripts/pair.py $profileDir rollback
python scripts/pair.py $profileDir status
```

Each rollback selects the preceding pair. Reconfigure the client with its
reported command and repeat the checks including reopening the original
document. Confirm the settings, allowed roots, token behavior and document
hashes. Fresh installation without an earlier pair has no rollback target.

## Recovery

- **Connection refused** — open FreeCAD and check the RPC listener on
  127.0.0.1:9875, then confirm the profile. Discovery alone works offline.
- **401, 403 or credentials rejected** — check the matching token and local
  access settings. Do not paste credentials into bug reports.
- **Protocol or version mismatch** — compare the command's version, status
  record and live addon version. Stop work and point the client at the
  correct executable or roll back. Restart FreeCAD after changing addon files.
- **Busy file or failed switch** — close the client and FreeCAD. Never force
  an overwrite. Check status and the live folder before retrying. An ordinary
  failure restores the old pair or leaves a pending journal if recovery failed.
- **Interrupted installer** — first verify that no installer remains running.
  Back up the profile. If present, rename only the stale
  `.mcp-freecad/writer.lock` out of the way. When `pending.json` exists run
  `python scripts/pair.py $profileDir recover` once. Check status, restore the
  recorded client command, then restart. If status cannot validate the pair,
  restore the complete backup and its client configuration. Unused staging
  directories are retained. Do not delete rollback environments.

## Maintainer checklist

From a clean checkout run the following with a new output directory outside
the checkout. The builder uses git archive at HEAD and builds the wheel from
the source distribution. It prints the digest of release.json.

```powershell
uv sync --locked --python 3.12
uv run --locked python scripts/bump_version.py --check
uv run --locked python scripts/tool_reference.py --check
uv run --locked pytest -q -ra
python scripts/release.py C:/cad/rc1
```

For a private upgrade fixture use a separate clone, run
`python scripts/bump_version.py 1.0.0rc2`, commit the three metadata files
in that clone only, and build to a different directory. Never distribute
the fixture as a public release. The registry ID is metadata only.

Record the exact tested commit, checksums, operating system, FreeCAD,
Python, SDK and RPC versions. Test manual and automatic startup, both access
modes, missing and wrong credentials, incompatible versions, a damaged
archive, a locked executable, an interrupted switch and migration both ways.
Collect an independent user's installation, P1, upgrade and rollback report.
Before stable release publish the matrix, limitations, report and digests.
A passing CI run does not replace that sign-off.
