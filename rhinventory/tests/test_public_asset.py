import uuid
from datetime import datetime

import pytest
from flask.testing import FlaskClient

from rhinventory.models.aggregates.floppy_disk_capture import FloppyDiskCapture
from rhinventory.models.aggregates.statement import Statement
from rhinventory.models.asset import Asset, AssetCategory, AssetCondition
from rhinventory.models.asset_attributes import AssetTag, Company, Medium, Packaging, Platform
from rhinventory.models.computers import HardwareType
from rhinventory.models.enums import Privacy
from rhinventory.models.file import File, FileCategory, FileStore
from rhinventory.models.properties.properties import properties


def public_asset(name: str, **kwargs) -> Asset:
    return Asset(**{"organization_id": 1, "category": AssetCategory.game, "name": name,
                    "_privacy": Privacy.public, **kwargs})


def file(filepath: str, category: FileCategory, **kwargs) -> File:
    return File(**{"filepath": filepath, "storage": FileStore.local, "category": category,
                   "privacy": Privacy.public, **kwargs})


def test_public_asset(anonymous_client: FlaskClient, db_session):
    project_tag = AssetTag(name="Projekt X", url="https://herniarchiv.cz/projects/x/",
                           link_title="Project X", is_project=True)
    thumbnail = file("photo.jpg", FileCategory.photo, has_thumbnail=True, size=1000)
    primary = file("cover.jpg", FileCategory.image, primary=True, title="Cover")
    tiff = file("scan.tiff", FileCategory.scan)
    dump = file("dump.7z", FileCategory.dump, size=2_600_000_000)
    asset = public_asset(
        "PMD 85-2", category=AssetCategory.computer, custom_code=96, model="85-2",
        serial="874016", product_codes=["VP-B-3"], note="Bez modulu Basic",
        name_en="", description="Some **bold** text", description_en="Some **bold** text in English",
        condition_new=AssetCondition.scuffed,
        made_public_at=datetime(2026, 6, 26, 12, 0),
        companies=[Company(name="Tesla Piešťany")], platforms=[Platform(name="PMD 85", slug="pmd-85")],
        mediums=[Medium(name="Casette", name_cs="Kazeta", name_en="Cassette")],
        packaging=[Packaging(name="Case", name_cs="Pouzdro", name_en="")],
        hardware_type=HardwareType(name="Computer"), tags=[project_tag],
        files=[
            thumbnail, primary, tiff, dump,
            file("private.jpg", FileCategory.photo, has_thumbnail=True, privacy=Privacy.private),
            file("deleted.jpg", FileCategory.photo, has_thumbnail=True, is_deleted=True),
            file("private.7z", FileCategory.dump, privacy=Privacy.private_implicit),
        ],
    )
    db_session.add(asset)
    db_session.commit()
    redump, mobygames = properties[0], properties[5]
    db_session.add_all([
        Statement(id=uuid.UUID(int=1), subject_id=asset.id, property_id=redump.id,
                  value="http://redump.org/disc/1/"),
        Statement(id=uuid.UUID(int=2), subject_id=asset.id, property_id=uuid.UUID(int=99),
                  value="unknown property"),
        Statement(id=uuid.UUID(int=3), subject_id=asset.id, property_id=mobygames.id,
                  value="https://www.mobygames.com/", deleted_at=datetime(2026, 1, 1)),
    ])
    db_session.commit()

    response = anonymous_client.get(f"/public-asset/{asset.id}.json")
    assert response.status_code == 200
    data = response.json
    assert data["id"] == asset.id
    assert data["slug"] == "pmd-85-2"
    assert data["name"] == "PMD 85-2"
    assert data["code"] == "PC96"
    assert data["category_exposes_number"] is True
    assert data["category"]["key"] == "computer"
    assert data["organization"]["name"] == "Testing z.s."
    assert data["name_cs"] is None
    assert data["name_en"] is None
    assert data["description"] == "Some **bold** text"
    assert data["description_cs"] is None
    assert data["description_en"] == "Some **bold** text in English"
    assert data["note"] == "Bez modulu Basic"
    assert data["model"] == "85-2"
    assert data["serial"] == "874016"
    assert data["product_codes"] == ["VP-B-3"]
    assert data["condition"] == "scuffed"
    assert data["made_public_at"] == "2026-06-26T12:00:00"
    assert [company["name"] for company in data["companies"]] == ["Tesla Piešťany"]
    assert [platform["name"] for platform in data["platforms"]] == ["PMD 85"]
    assert [(m["name"], m["name_cs"], m["name_en"]) for m in data["mediums"]] == [
        ("Casette", "Kazeta", "Cassette"),
    ]
    # An empty translation is no translation
    assert [(p["name"], p["name_cs"], p["name_en"]) for p in data["packaging"]] == [
        ("Case", "Pouzdro", None),
    ]
    assert [(p["name"], p["name_cs"], p["name_en"]) for p in data["platforms"]] == [
        ("PMD 85", None, None),
    ]
    assert data["hardware_type"]["name"] == "Computer"
    assert "name_cs" not in data["companies"][0]
    assert data["tags"] == [{
        "id": project_tag.id, "name": "Projekt X", "list_path": data["tags"][0]["list_path"],
        "description": None, "url": "https://herniarchiv.cz/projects/x/",
        "link_title": "Project X", "is_collection": False, "is_project": True, "is_post": False,
    }]

    # Primary first; private, deleted and undisplayable images left out
    assert data["images"] == [
        {"id": primary.id, "url": f"/files/{primary.id}/cover.jpg",
         "thumbnail_url": f"/files/{primary.id}", "title": "Cover", "size": None},
        {"id": thumbnail.id, "url": f"/files/{thumbnail.id}/photo.jpg",
         "thumbnail_url": f"/files/{thumbnail.id}/thumb", "title": None, "size": 1000},
    ]
    assert [(f["filename"], f["category"]) for f in data["files"]] == [
        ("dump.7z", "dump"), ("scan.tiff", "scan"),
    ]
    assert data["files"][0]["url"] == f"/files/{dump.id}/dump.7z"
    assert data["files"][0]["size"] == 2_600_000_000

    assert data["statements"] == [{
        "property_id": str(redump.id), "property": "Redump URL",
        "value": "http://redump.org/disc/1/",
    }]
    assert data["floppy_disk_captures"] == []


def test_public_asset_minimal(anonymous_client: FlaskClient, db_session):
    asset = public_asset("Ni-Bi-Ru", organization_id=None)
    db_session.add(asset)
    db_session.commit()

    data = anonymous_client.get(f"/public-asset/{asset.id}.json").json
    assert data["code"] == f"{asset.id:05}"
    assert data["category_exposes_number"] is False
    assert data["organization"] is None
    assert data["description"] is None
    assert data["condition"] is None
    assert data["hardware_type"] is None
    assert data["product_codes"] == []
    assert data["images"] == data["files"] == data["tags"] == data["statements"] == []
    assert data["parents"] == data["children"] == data["locations"] == data["contents"] == []
    assert data["hidden_children"] == data["hidden_contents"] == 0


@pytest.mark.parametrize("privacy", [Privacy.private, Privacy.private_implicit, Privacy.unlinked])
@pytest.mark.parametrize("client_fixture", ["anonymous_client", "client"])
def test_hidden_asset(request, db_session, privacy: Privacy, client_fixture: str):
    # Also for staff: herniarchiv.cz shows what visitors may see
    test_client: FlaskClient = request.getfixturevalue(client_fixture)
    asset = public_asset("Hidden", _privacy=privacy)
    db_session.add(asset)
    db_session.commit()

    response = test_client.get(f"/public-asset/{asset.id}.json")
    assert response.status_code == 404
    assert response.json == {"hidden": True}


def test_missing_asset(anonymous_client: FlaskClient):
    response = anonymous_client.get("/public-asset/12345.json")
    assert response.status_code == 404
    assert response.json == {"hidden": False}


def test_public_asset_relations(anonymous_client: FlaskClient, db_session):
    shelf = public_asset("Shelf", category=AssetCategory.location)
    box = public_asset("Box", category=AssetCategory.location, _privacy=Privacy.private, parent=shelf)
    grandparent = public_asset("Grandparent")
    parent = public_asset("Parent", _privacy=Privacy.private, parent=grandparent)
    asset = public_asset("Asset", parent=parent, location=box, files=[
        file("photo.jpg", FileCategory.photo, has_thumbnail=True),
    ])
    child = public_asset("Child", parent=asset)
    public_asset("Hidden child", _privacy=Privacy.private, parent=asset)
    db_session.add(asset)
    db_session.commit()

    data = anonymous_client.get(f"/public-asset/{asset.id}.json").json
    assert data["parents"] == [
        {"hidden": False, "id": grandparent.id, "slug": "grandparent", "name": "Grandparent",
         "code": f"{grandparent.id:05}", "category": "game", "image": None},
        {"hidden": True},
    ]
    assert data["locations"] == [
        {"hidden": False, "id": shelf.id, "slug": "shelf", "name": "Shelf",
         "code": f"{shelf.id:05}", "category": "location", "image": None},
        {"hidden": True},
    ]
    assert [card["name"] for card in data["children"]] == ["Child"]
    assert data["children"][0]["id"] == child.id
    assert data["hidden_children"] == 1

    # A card shows the related asset's primary image
    data = anonymous_client.get(f"/public-asset/{child.id}.json").json
    image_id = asset.files[0].id
    assert data["parents"][-1]["image"] == f"/files/{image_id}/thumb"

    # The private box lists nothing, the public shelf lists the box as hidden
    data = anonymous_client.get(f"/public-asset/{shelf.id}.json").json
    assert data["children"] == []
    assert data["hidden_children"] == 1


def test_public_asset_contents(anonymous_client: FlaskClient, db_session):
    box = public_asset("Box", category=AssetCategory.location)
    db_session.add_all([
        box,
        public_asset("Cassette", location=box),
        public_asset("Hidden cassette", location=box, _privacy=Privacy.private),
    ])
    db_session.commit()

    data = anonymous_client.get(f"/public-asset/{box.id}.json").json
    assert [card["name"] for card in data["contents"]] == ["Cassette"]
    assert data["hidden_contents"] == 1


def test_public_asset_floppy_disk_captures(anonymous_client: FlaskClient, db_session):
    asset = public_asset("Disk")
    db_session.add(asset)
    db_session.commit()
    db_session.add_all([
        FloppyDiskCapture(id=uuid.UUID(int=2), asset_id=asset.id, dumped_at=datetime(2025, 10, 3, 16, 52),
                          operator_name="Operator", drive_name="Drive A", converted=True,
                          has_errors=True, error_count=3),
        FloppyDiskCapture(id=uuid.UUID(int=1), asset_id=asset.id, dumped_at=datetime(2025, 1, 1)),
    ])
    db_session.commit()

    data = anonymous_client.get(f"/public-asset/{asset.id}.json").json
    assert data["floppy_disk_captures"] == [
        {"dumped_at": "2025-01-01T00:00:00", "operator_name": None, "drive_name": None,
         "converted": None, "has_errors": None, "error_count": None, "parsing_errors": None},
        {"dumped_at": "2025-10-03T16:52:00", "operator_name": "Operator", "drive_name": "Drive A",
         "converted": True, "has_errors": True, "error_count": 3, "parsing_errors": None},
    ]


@pytest.mark.parametrize("field", ["category", "companies", "platforms", "mediums", "packaging",
                                   "hardware_type", "tags"])
def test_public_asset_list_paths(anonymous_client: FlaskClient, db_session, field: str):
    """Each list path filters the asset list to the assets with that exact value."""
    attributes = dict(
        category=AssetCategory.computer, companies=[Company(name="Tesla")],
        platforms=[Platform(name="PMD 85", slug="pmd-85")], mediums=[Medium(name="Tape")],
        packaging=[Packaging(name="Box")], hardware_type=HardwareType(name="Micro"),
        tags=[AssetTag(name="Blog 1")],
    )
    asset = public_asset("Matching asset", custom_code=1, **attributes)
    db_session.add_all([
        asset,
        public_asset("Other asset", category=AssetCategory.console, custom_code=2,
                     companies=[Company(name="Tesla Piešťany")],
                     platforms=[Platform(name="PMD 85-2", slug="pmd-85-2")],
                     mediums=[Medium(name="Tape 2")], packaging=[Packaging(name="Box 2")],
                     hardware_type=HardwareType(name="Micro 2"), tags=[AssetTag(name="Blog 10")]),
    ])
    db_session.commit()

    value = anonymous_client.get(f"/public-asset/{asset.id}.json").json[field]
    list_path = (value[0] if isinstance(value, list) else value)["list_path"]
    assert list_path.startswith("/asset/?flt1_")

    assert "Other asset" in anonymous_client.get("/asset/").get_data(as_text=True)
    page = anonymous_client.get(list_path).get_data(as_text=True)
    assert "Matching asset" in page
    assert "Other asset" not in page
