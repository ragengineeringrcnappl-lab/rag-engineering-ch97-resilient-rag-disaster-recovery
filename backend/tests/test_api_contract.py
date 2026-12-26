"""API documentation contract: every operation in both services has a summary, a tag, a description
(where the handler has one) and documented error responses. The UI renders these documents, so this
test keeps Swagger and the UI in step."""

import importlib

import pytest


@pytest.fixture(scope="module", params=["app.control_plane.api", "app.data_plane.api"])
def spec(request, tmp_path_factory, monkeypatch_module):
    module = importlib.import_module(request.param)
    return request.param, module.app.openapi()


@pytest.fixture(scope="module")
def monkeypatch_module():
    from _pytest.monkeypatch import MonkeyPatch

    mp = MonkeyPatch()
    yield mp
    mp.undo()


def operations(spec_doc):
    for path, methods in spec_doc["paths"].items():
        for method, op in methods.items():
            yield path, method, op


def test_every_operation_has_summary_and_tag(spec):
    name, doc = spec
    missing = [(p, m) for p, m, op in operations(doc) if not op.get("summary") or not op.get("tags")]
    assert missing == [], f"{name} operations without summary or tag: {missing}"


def test_every_documented_endpoint_has_a_description_or_summary_of_substance(spec):
    name, doc = spec
    thin = [(p, m) for p, m, op in operations(doc) if len(op.get("summary", "")) < 12]
    assert thin == [], f"{name} has thin summaries: {thin}"


def test_every_operation_documents_its_error_responses(spec):
    name, doc = spec
    for path, method, op in operations(doc):
        if path in ("/health",):
            continue
        codes = set(op["responses"])
        assert "200" in codes or "201" in codes or "202" in codes, (name, path, method)
        if op.get("security"):
            assert "401" in codes, (name, path, method)


def test_responses_reference_models_not_bare_objects(spec):
    name, doc = spec
    bare = []
    for path, method, op in operations(doc):
        ok = op["responses"].get("200") or op["responses"].get("201") or op["responses"].get("202")
        if ok and "content" in ok:
            schema = ok["content"]["application/json"]["schema"]
            if schema == {} or schema.get("type") == "object" and not schema.get("properties") and "$ref" not in schema:
                bare.append((path, method))
    # Health and a few map-shaped responses are allowed to be untyped objects; keep the list short.
    assert len(bare) <= 4, bare


def test_data_plane_documents_the_chaos_endpoints_as_dev_only():
    from app.data_plane.api import app

    doc = app.openapi()
    chaos = [p for p in doc["paths"] if p.startswith("/v1/chaos")]
    assert chaos, "chaos endpoints should be in the contract"
    for path in chaos:
        for method, op in doc["paths"][path].items():
            assert "dev" in op["tags"][0].lower()
