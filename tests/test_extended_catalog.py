"""Schema 2 metadata, selection and publication checks."""

import json
from pathlib import Path

import pytest
from test_rpc_handlers import rpc_module  # noqa: F401


@pytest.fixture
def entry(request: pytest.FixtureRequest) -> dict:
    request.getfixturevalue("rpc_module")
    return {
        "sku": "N-6",
        "revision": "1",
        "family": "fastener",
        "kind": "nut",
        "size": 6,
        "unit": "mm",
        "material": "unspecified",
        "source": "fixture",
        "terms": "MIT",
        "model": "simplified",
        "dimensions": {"length": 6, "bore": 6.2, "flats": 12},
        "file": "Nut.FCStd",
        "sha256": "a" * 64,
    }


def write(root: Path, *items: dict) -> None:
    (root / "manifest.json").write_text(json.dumps({"schema": 2, "items": items}))


@pytest.mark.parametrize(
    "field",
    [
        "sku",
        "revision",
        "family",
        "kind",
        "size",
        "unit",
        "material",
        "source",
        "terms",
        "model",
        "dimensions",
        "file",
        "sha256",
    ],
)
def test_missing_metadata(tmp_path: Path, entry: dict, field: str) -> None:
    from rpc_server.catalog import catalog

    del entry[field]
    write(tmp_path, entry)
    result = catalog(None, None, (tmp_path,), "search", {"catalog_dir": str(tmp_path)})
    assert not result["success"] and result["mutation_outcome"] == "not_started"


@pytest.mark.parametrize(
    "bad",
    [
        {"source": " "},
        {"terms": ""},
        {"material": None},
        {"model": "standard"},
        {"file": "../N.FCStd"},
        {"file": "C:N.FCStd"},
        {"size": True},
        {"size": 0},
        {"unit": "cm"},
        {"sha256": "X" * 64},
        {"dimensions": {"length": 6, "bore": 5, "flats": 12}},
        {"dimensions": {"length": 6, "bore": 6, "flats": 6}},
    ],
)
def test_bad_entry(tmp_path: Path, entry: dict, bad: dict) -> None:
    from rpc_server.catalog import manifest

    write(tmp_path, dict(entry, **bad))
    with pytest.raises(ValueError):
        manifest(tmp_path)


def test_order_and_duplicates(tmp_path: Path, entry: dict) -> None:
    from rpc_server.catalog import catalog, manifest

    second = dict(entry, revision="2", file="nut2.FCStd")
    write(tmp_path, second, entry)
    args = {"catalog_dir": str(tmp_path), "family": "fastener", "size": 6, "unit": "mm"}
    result = catalog(None, None, (tmp_path,), "search_filtered", args)
    assert result["match"] == "ambiguous" and result["items"] == [entry, second]
    for changes, match in [
        ({"size": 7}, "missing"),
        ({"unit": "in"}, "missing"),
        ({"revision": "2"}, "unique"),
    ]:
        assert (
            catalog(None, None, (tmp_path,), "search_filtered", dict(args, **changes))[
                "match"
            ]
            == match
        )
    for extra in [entry, dict(second, file="NUT.FCStd")]:
        write(tmp_path, entry, extra)
        with pytest.raises(ValueError):
            manifest(tmp_path)
    (tmp_path / "manifest.json").write_text('{"schema":1,"schema":2,"items":[]}')
    with pytest.raises(ValueError):
        manifest(tmp_path)
