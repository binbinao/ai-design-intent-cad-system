"""The RFQ container: the commercial document, kept separate from the design.

ADR-0024 splits the two documents: the RFQ carries customer information, the
material and the unmet requirements; the intent record carries the change log
and nothing else.  ADR-0025 adds the hard edge — one RFQ holds exactly one
intent record, so a second link has to be refused with a reason a user can act
on rather than silently ignored.

These tests are about that separation as it is observable from outside:

* creating an RFQ records the customer and names the one design it belongs to;
* editing the customer leaves the change log byte-for-byte unchanged;
* material and unmet requirements are RFQ fields, not log fields;
* a second intent record is refused, and the RFQ keeps the first one.

Seam A's input changes here too — a derivation reads its material and unmet
requirements from the RFQ instead of being handed a material on the side.
"""

import json

import pytest
from app.deriver import derive
from app.intent import start_record
from app.rfq import Customer, IntentRecordRef, Material, Rfq, UnmetRequirement
from app.settings import Settings
from app.template import load_template
from fastapi.testclient import TestClient

DEFAULTS = {
    "length": "120 mm",
    "width": "60 mm",
    "height": "30 mm",
    "wall_thickness": "2.5 mm",
    "draft_angle": "1.5 deg",
    "hole_diameter": "6 mm",
    "hole_inset": "12 mm",
}


@pytest.fixture
def settings(engine_settings, repo_root, data_dir) -> Settings:
    return Settings(
        solidcraft_cli=engine_settings["cli"],
        solidcraft_version=engine_settings["version"],
        derive_timeout_seconds=float(engine_settings["timeout"]),
        data_dir=data_dir,
        repo_root=repo_root,
    )


@pytest.fixture
def client(settings, monkeypatch):
    from app import main

    monkeypatch.setattr(main, "get_settings", lambda: settings)
    return TestClient(main.create_app())


def test_creating_an_rfq_records_the_customer_and_names_the_one_design(
    client, data_dir
):
    response = client.post(
        "/api/rfqs",
        json={
            "template_id": "bracket",
            "customer": {
                "name": "上海某汽车零部件",
                "contact": "张工 zhang@example.com",
                "note": "首批 5 万件,8 月量产",
            },
        },
    )

    assert response.status_code == 201
    body = response.json()

    assert body["customer"] == {
        "name": "上海某汽车零部件",
        "contact": "张工 zhang@example.com",
        "note": "首批 5 万件,8 月量产",
    }

    # The material is an RFQ field, with its provenance spelled out (ADR-0018).
    assert body["material"]["grade"] == "PA66-GF30"
    assert body["material"]["density_g_cm3"] == 1.36
    assert body["material"]["density_source"] == "builtin_table"

    # "Which design is this RFQ?" is answerable without opening the log, and the
    # design is reachable from here.
    assert body["intent_record"]["id"] == body["rfq_id"]
    assert body["intent_record"]["change_count"] == 1
    assert body["intent_record"]["latest_revision"] == 1
    assert body["design"]["read_url"] == f"/api/records/{body['rfq_id']}"
    assert body["design"]["glb_url"].endswith(".glb")

    design = client.get(body["design"]["read_url"]).json()
    assert design["revision"] == 1
    assert design["bom"]["material_grade"] == body["material"]["grade"]

    # Read back through the RFQ surface: same document, not a second one.
    again = client.get(f"/api/rfqs/{body['rfq_id']}").json()
    assert again["customer"]["name"] == "上海某汽车零部件"
    assert again["intent_record"]["latest_revision"] == 1

    on_disk = json.loads((data_dir / "records" / body["rfq_id"] / "rfq.json").read_text())
    assert on_disk["customer"]["name"] == "上海某汽车零部件"
    assert on_disk["intent_record"]["id"] == body["rfq_id"]


def test_filling_in_customer_info_never_appends_to_the_intent_record(client, data_dir):
    created = client.post(
        "/api/rfqs", json={"template_id": "bracket", "customer": {"name": "旧名字公司"}}
    ).json()
    rfq_id = created["rfq_id"]
    log_file = data_dir / "records" / rfq_id / "intent.jsonl"
    before = log_file.read_bytes()

    response = client.patch(
        f"/api/rfqs/{rfq_id}/customer",
        json={"name": "新名字公司", "note": "客户改名,联系人也换了"},
    )

    assert response.status_code == 200
    assert response.json()["customer"] == {
        "name": "新名字公司",
        "contact": "",
        "note": "客户改名,联系人也换了",
    }

    # A commercial edit is not a design change: the log is untouched, and the
    # customer's name never enters it.
    assert log_file.read_bytes() == before
    assert "新名字公司" not in before.decode("utf-8")
    assert response.json()["intent_record"]["change_count"] == 1
    assert len(client.get(f"/api/records/{rfq_id}/changes").json()["changes"]) == 1


def test_the_rfq_holds_material_and_unmet_requirements_not_the_log(client, data_dir):
    created = client.post("/api/rfqs", json={"template_id": "bracket"}).json()
    rfq_id = created["rfq_id"]
    directory = data_dir / "records" / rfq_id

    rfq_doc = json.loads((directory / "rfq.json").read_text())
    assert rfq_doc["material"]["grade"] == "PA66-GF30"
    assert rfq_doc["material"]["density_g_cm3"] == 1.36
    assert rfq_doc["unmet_requirements"] == []

    for line in (directory / "intent.jsonl").read_text().splitlines():
        entry = json.loads(line)
        assert "material" not in entry
        assert "unmet_requirements" not in entry
        assert "material" not in entry["parameters"]


def test_unmet_requirements_are_collected_on_the_rfq_and_visible_in_it(
    client, data_dir
):
    created = client.post("/api/rfqs", json={"template_id": "bracket"}).json()
    rfq_id = created["rfq_id"]

    recorded = client.post(
        f"/api/rfqs/{rfq_id}/unmet-requirements",
        json={"text": "这里要加个卡扣", "reason": "模板 bracket 没有卡扣相关参数"},
    )
    assert recorded.status_code == 201

    view = client.get(f"/api/rfqs/{rfq_id}").json()
    unmet = view["unmet_requirements"]
    assert [entry["text"] for entry in unmet] == ["这里要加个卡扣"]
    assert unmet[0]["reason"] == "模板 bracket 没有卡扣相关参数"
    assert unmet[0]["recorded_at"].endswith("Z")

    # Collecting it on the RFQ does not turn it into a change of the design.
    log_file = data_dir / "records" / rfq_id / "intent.jsonl"
    assert len(client.get(f"/api/records/{rfq_id}/changes").json()["changes"]) == 1
    assert "卡扣" not in log_file.read_text()
    assert recorded.json()["intent_record"]["change_count"] == 1


def test_attaching_a_second_intent_record_is_refused_with_an_explanation(client):
    first = client.post("/api/rfqs", json={"template_id": "bracket"}).json()
    second = client.post("/api/rfqs", json={"template_id": "bracket"}).json()

    response = client.post(
        f"/api/rfqs/{first['rfq_id']}/intent-record",
        json={"record_id": second["rfq_id"]},
    )

    assert response.status_code == 409
    failure = response.json()["failure"]
    assert failure["kind"] == "conflict"
    assert "一条" in failure["message"]
    assert "意图记录" in failure["message"]
    assert failure["fields"]["rfq_id"] == first["rfq_id"]
    assert failure["fields"]["current_record_id"] == first["rfq_id"]
    assert failure["fields"]["requested_record_id"] == second["rfq_id"]

    # Refused, not partly applied: the RFQ still points at its own record.
    after = client.get(f"/api/rfqs/{first['rfq_id']}").json()
    assert after["intent_record"]["id"] == first["rfq_id"]

    # Re-stating the same link is a no-op, not an error.
    again = client.post(
        f"/api/rfqs/{first['rfq_id']}/intent-record",
        json={"record_id": first["rfq_id"]},
    )
    assert again.status_code == 200
    assert again.json()["intent_record"]["id"] == first["rfq_id"]


def test_a_customer_needs_a_name_and_the_refusal_says_which_field(client):
    response = client.post(
        "/api/rfqs", json={"template_id": "bracket", "customer": {"name": "   "}}
    )

    assert response.status_code == 422
    failure = response.json()["failure"]
    assert failure["kind"] == "invalid_parameters"
    assert failure["fields"]["field"] == "customer.name"


def test_the_two_documents_stay_distinguishable_when_both_are_read(client):
    created = client.post(
        "/api/rfqs", json={"template_id": "bracket", "customer": {"name": "某客户"}}
    ).json()
    rfq_id = created["rfq_id"]

    design = client.get(f"/api/records/{rfq_id}").json()
    container = client.get(f"/api/rfqs/{rfq_id}").json()

    # The design payload is still about geometry: no customer, no material grade
    # at the top level, because those belong to the container.
    assert "customer" not in design
    assert "unmet_requirements" not in design
    assert design["record_id"] == rfq_id
    assert design["revision"] == 1

    # The container payload does not restate the design under its own name: it
    # points at it.
    assert container["customer"]["name"] == "某客户"
    assert container["design"]["read_url"] == f"/api/records/{rfq_id}"
    assert container["material"]["grade"] == "PA66-GF30"

    # A change to the design does not rewrite the container, and vice versa.
    client.post(f"/api/records/{rfq_id}/parameters", json={"changes": {"length": "240 mm"}})
    after = client.get(f"/api/rfqs/{rfq_id}").json()
    assert after["customer"]["name"] == "某客户"
    assert after["intent_record"]["latest_revision"] == 2
    assert after["design"]["parameters"]["length"] == "240 mm"


def test_commercial_work_needs_no_engine(client, settings, monkeypatch):
    """Opening an RFQ or editing the customer must not depend on the binary.

    A customer's name has no reason to require a 584 MB engine to be executable,
    and the whole point of keeping the commercial layer separate (ADR-0024) is
    that it stands on its own.
    """
    created = client.post(
        "/api/rfqs", json={"template_id": "bracket", "customer": {"name": "某客户"}}
    ).json()
    rfq_id = created["rfq_id"]

    from app import main

    def explode(_settings):
        raise AssertionError("commercial endpoints must not check the engine")

    monkeypatch.setattr(main, "_ensure_engine", explode)

    assert client.get(f"/api/rfqs/{rfq_id}").status_code == 200
    assert (
        client.patch(f"/api/rfqs/{rfq_id}/customer", json={"note": "改了备注"}).status_code
        == 200
    )


def test_a_parameter_change_is_weighed_with_the_rfq_material_not_a_default(
    client, data_dir
):
    """The design history must record the mass this RFQ's material produces.

    The RFQ owns the material (ADR-0024), so a change recorded while the RFQ
    quotes PA6-GF15 has to carry a mass computed from that density.  Deriving
    with a built-in default instead would put a number in the log that no reader
    could reconcile with the material on the container.
    """
    created = client.post("/api/rfqs", json={"template_id": "bracket"}).json()
    rfq_id = created["rfq_id"]

    # Swapping the material is ticket #12's interaction; here the container is
    # simply edited on disk to say what this RFQ quotes.
    document_path = data_dir / "records" / rfq_id / "rfq.json"
    document = json.loads(document_path.read_text(encoding="utf-8"))
    document["material"] = {
        "grade": "PA6-GF15",
        "density_g_cm3": 2.0,
        "density_source": "user_input",
    }
    document_path.write_text(json.dumps(document), encoding="utf-8")

    response = client.post(
        f"/api/records/{rfq_id}/parameters", json={"changes": {"length": "240 mm"}}
    )
    assert response.status_code == 200

    assert response.json()["bom"]["material_grade"] == "PA6-GF15"
    assert response.json()["bom"]["density_g_cm3"] == 2.0

    quality = client.get(f"/api/records/{rfq_id}/changes").json()["changes"][-1]["quality"]
    assert quality["material_grade"] == "PA6-GF15"
    assert quality["density_g_cm3"] == 2.0


def test_an_unknown_rfq_is_reported_by_id(client):
    response = client.get("/api/rfqs/not-a-real-rfq")

    assert response.status_code == 404
    assert "not-a-real-rfq" in response.json()["failure"]["message"]


def test_an_rfq_written_before_the_container_existed_still_opens(client, data_dir):
    """`rfq.json` used to be two fields; keeping it readable is cheaper than a migration."""
    directory = data_dir / "records" / "legacy-0001"
    directory.mkdir(parents=True)
    (directory / "rfq.json").write_text(
        json.dumps(
            {
                "record_id": "legacy-0001",
                "template_id": "bracket",
                "material": {
                    "grade": "PA66-GF30",
                    "density_g_cm3": 1.36,
                    "density_source": "builtin_table",
                },
            }
        )
    )
    start_record(
        directory / "intent.jsonl",
        template_id="bracket",
        parameters=DEFAULTS,
        engine_version=_engine_version(client),
        template_version=_template_version(client),
    )

    body = client.get("/api/rfqs/legacy-0001").json()

    assert body["rfq_id"] == "legacy-0001"
    assert body["customer"] == {"name": "", "contact": "", "note": ""}
    assert body["material"]["grade"] == "PA66-GF30"
    assert body["intent_record"]["id"] == "legacy-0001"


def test_seam_a_takes_material_and_unmet_requirements_from_the_rfq(
    scratch, settings, bracket_template
):
    template = load_template(bracket_template)
    record_path = scratch / "intent.jsonl"
    start_record(
        record_path,
        template_id=template.template_id,
        parameters=DEFAULTS,
        engine_version=settings.solidcraft_version,
        template_version=template.version,
    )

    rfq = Rfq(
        rfq_id="rfq-0001",
        created_at="2026-01-01T00:00:00Z",
        customer=Customer(name="某客户"),
        material=Material(
            grade="PA6-GF15", density_g_cm3=2.0, density_source="user_input"
        ),
        intent_record=IntentRecordRef(id="rfq-0001"),
        unmet_requirements=(
            UnmetRequirement(
                text="这里要加个卡扣",
                reason="模板 bracket 没有卡扣相关参数",
                recorded_at="2026-01-01T00:00:00Z",
            ),
        ),
    )

    result = derive(
        rfq=rfq,
        record_path=record_path,
        template_dir=bracket_template,
        out_dir=scratch / "out",
        settings=settings,
    )

    # The BOM speaks for the RFQ's material, not for a default.
    assert result.bom.grade == "PA6-GF15"
    assert result.bom.density_g_cm3 == 2.0
    assert result.bom.density_source == "user_input"
    assert result.bom.mass_g == pytest.approx(result.volume_mm3 * 2.0 / 1000, abs=0.01)
    # And the unmet requirements come out with the design, because the
    # deliverable needs them (ADR-0021).
    assert [entry.text for entry in result.unmet_requirements] == ["这里要加个卡扣"]
    assert result.glb_path.is_file()


# -- helpers ---------------------------------------------------------------


def _template_version(client):
    return client.get("/api/templates/bracket").json()["version"]


def _engine_version(client):
    return client.get("/api/health").json()["engine_version"]
