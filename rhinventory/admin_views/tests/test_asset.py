import pytest
from flask.testing import FlaskClient

from rhinventory.admin_views.asset import AssetView
from rhinventory.models.asset import Asset, AssetCategory
from rhinventory.models.asset_attributes import AssetTag, Platform
from rhinventory.models.enums import Privacy


def test_asset_list(client: FlaskClient):
    response = client.get("/asset/")
    assert response.status_code == 200


def test_asset_list_links_have_no_return_url(client: FlaskClient, db_session):
    asset = Asset(name="PMD 85-2", category=AssetCategory.computer, organization_id=1)
    db_session.add(asset)
    db_session.commit()

    html = client.get("/asset/?page_size=20").data.decode('utf-8')
    assert f'href="/asset/{asset.id}-pmd-85-2"' in html
    assert f'/asset/{asset.id}?url=' not in html
    assert 'title="View Record"' not in html
    assert 'title="Edit Record"' in html


def test_asset_new(client: FlaskClient):
    url = "/asset/new/"
    asset_name = "Test Object 123"

    client.get(url)
    response = client.post(url, data={
        "organization": "1",
        "category": AssetCategory.game.name,
        "name": asset_name,
    }, follow_redirects=False)
    assert response.status_code in (302, 200)

    response = client.get("/asset/")
    assert response.status_code == 200
    assert asset_name in response.data.decode('utf-8')

    response = client.get("/asset/details/?id=1")
    assert response.status_code == 200
    assert asset_name in response.data.decode('utf-8')

    response = client.get("/asset/edit/?id=1")
    assert response.status_code == 200
    assert asset_name in response.data.decode('utf-8')


def test_asset_bulk_new(client: FlaskClient, db_session):
    response = client.post("/asset/bulk_new/?category=game", data={
        "organization": "1",
        "category": AssetCategory.game.name,
        "name": "Bulk One\nBulk Two\n",
    })

    assets = db_session.query(Asset).filter(Asset.name.like("Bulk %")).order_by(Asset.id).all()
    assert [a.name for a in assets] == ["Bulk One", "Bulk Two"]
    assert response.status_code == 302
    assert f"selected={assets[0].id},{assets[1].id}" in response.location
    assert "print=" not in response.location


def test_asset_bulk_new_save_and_print(client: FlaskClient, db_session):
    response = client.post("/asset/bulk_new/?category=game", data={
        "organization": "1",
        "category": AssetCategory.game.name,
        "name": "Bulk One\nBulk Two",
        "_save_and_print": "Save and Print Label",
    })

    assert response.status_code == 302
    assert "print=1" in response.location

    response = client.get(response.location)
    assert response.status_code == 200
    # The labels pane picks up ?print=1 and clicks its print link
    assert "searchParams.get('print')" in response.data.decode('utf-8')


def test_asset_edit_sets_platforms(client: FlaskClient, db_session):
    platform = Platform.from_name("NES")
    asset = Asset(organization_id=1, category=AssetCategory.game, name="Platform Game")
    db_session.add_all([platform, asset])
    db_session.commit()

    response = client.post(f"/asset/edit/?id={asset.id}", data={
        "organization": "1",
        "category": AssetCategory.game.name,
        "name": "Platform Game",
        "platforms": [str(platform.id)],
    })
    assert response.status_code == 302

    db_session.expire_all()
    assert [p.name for p in db_session.get(Asset, asset.id).platforms] == ["NES"]
    assert db_session.get(Platform, platform.id).last_used is not None

    response = client.get(f"/asset/details/?id={asset.id}")
    html = response.data.decode('utf-8')
    assert "<strong>Platforms</strong>" in html
    assert "NES" in html


def test_asset_list_filters(client: FlaskClient, db_session, app):
    nes, snes = Platform.from_name("NES"), Platform.from_name("SNES")
    tag = AssetTag(name="Boxed")
    on_nes = Asset(organization_id=1, category=AssetCategory.game, name="Plays on NES", platforms=[nes])
    on_snes = Asset(organization_id=1, category=AssetCategory.game, name="Plays on SNES", platforms=[snes], tags=[tag])
    db_session.add_all([on_nes, on_snes])
    db_session.commit()

    asset_view = next(view for view in app.extensions['admin'][0]._views if isinstance(view, AssetView))
    platform_filter_index = next(
        index for index, flt in enumerate(asset_view._filters)
        if flt.column.table.name == 'platforms' and flt.operation() == 'equals'
    )
    html = client.get(f"/asset/?flt1_{platform_filter_index}=NES").data.decode('utf-8')
    assert "Plays on NES" in html
    assert "Plays on SNES" not in html

    # Filters are addressed by index, and the tag filter's is hardcoded in links
    html = client.get("/asset/?flt1_45=Boxed").data.decode('utf-8')
    assert "Plays on SNES" in html
    assert "Plays on NES" not in html


def add_assets(db_session, privacies) -> list[Asset]:
    assets = [
        Asset(organization_id=1, category=AssetCategory.game, name=f"Asset {i}", privacy=privacy)
        for i, privacy in enumerate(privacies)
    ]
    db_session.add_all(assets)
    db_session.commit()
    return assets


def test_asset_details_links_to_list_page(client: FlaskClient, db_session, monkeypatch):
    monkeypatch.setattr(AssetView, "page_size", 2)
    # The list is sorted newest first: pages are [4, 3], [2, 1], [0]
    assets = add_assets(db_session, [Privacy.public] * 5)

    expected_pages = {0: "page=2&amp;", 1: "page=1&amp;", 2: "page=1&amp;", 3: "", 4: ""}
    for index, page in expected_pages.items():
        asset_id = assets[index].id
        response = client.get(f"/asset/{asset_id}")
        html = response.data.decode('utf-8')
        assert "Sbírka předmětů spolku Herní historie" in html
        assert f'href="/asset/?{page}highlight={asset_id}"' in html


def test_asset_details_list_page_skips_private_assets_for_anonymous(anonymous_client: FlaskClient, db_session, monkeypatch):
    monkeypatch.setattr(AssetView, "page_size", 2)
    # Anonymous users only see [2, 0] on the first page
    assets = add_assets(db_session, [Privacy.public, Privacy.private, Privacy.public, Privacy.private])

    asset_id = assets[0].id
    response = anonymous_client.get(f"/asset/{asset_id}")
    assert f'href="/asset/?highlight={asset_id}"' in response.data.decode('utf-8')

    # The highlight script finds the row by its checkbox
    response = anonymous_client.get(f"/asset/?highlight={asset_id}")
    assert f'class="action-checkbox" value="{asset_id}"' in response.data.decode('utf-8')


def test_asset_edit_translations(client: FlaskClient, db_session):
    asset = Asset(organization_id=1, category=AssetCategory.rewritable_media, name="Disketa 1.3 M-DOS")
    db_session.add(asset)
    db_session.commit()

    html = client.get(f"/asset/edit/?id={asset.id}").get_data(as_text=True)
    for field in ("name_cs", "name_en", "description_cs", "description_en"):
        assert f'name="{field}"' in html
    assert "Name (en)" in html

    response = client.post(f"/asset/edit/?id={asset.id}", data={
        "organization": "1",
        "category": AssetCategory.rewritable_media.name,
        "name": "Disketa 1.3 M-DOS",
        "name_en": "Floppy disk 1.3 M-DOS",
        "description_en": "A floppy disk with **M-DOS**.",
    })
    assert response.status_code == 302

    db_session.expire_all()
    asset = db_session.get(Asset, asset.id)
    assert asset.name == "Disketa 1.3 M-DOS"
    assert asset.name_en == "Floppy disk 1.3 M-DOS"
    assert asset.description_en == "A floppy disk with **M-DOS**."

    html = client.get(f"/asset/details/?id={asset.id}").get_data(as_text=True)
    assert "Name (en)" in html
    assert "Floppy disk 1.3 M-DOS" in html

    html = client.get("/asset/?search=Floppy").get_data(as_text=True)
    assert "Disketa 1.3 M-DOS" in html


def test_asset_bulk_new_has_no_translations(client: FlaskClient):
    html = client.get("/asset/bulk_new/?category=game").get_data(as_text=True)
    assert 'name="name"' in html
    assert 'name="name_en"' not in html
    assert 'name="description_en"' not in html


CANONICAL_EMBED_HEADERS = {'X-Forwarded-Prefix': '/inventory/_frame', 'X-Haweb-Embed': '1'}


@pytest.mark.parametrize("headers", [{}, CANONICAL_EMBED_HEADERS])
def test_asset_details_canonical_url_on_haweb(client: FlaskClient, db_session, app, headers):
    app.config["HAWEB_INVENTORY_URL"] = "https://herniarchiv.cz/inventory/"
    asset = Asset(organization_id=1, category=AssetCategory.game, name="PMD 85-2")
    nameless = Asset(organization_id=1, category=AssetCategory.game, name="???")
    db_session.add_all([asset, nameless])
    db_session.commit()

    html = client.get(f"/asset/{asset.id}", headers=headers).get_data(as_text=True)
    url = f"https://herniarchiv.cz/inventory/asset/{asset.id}-pmd-85-2"
    assert f'<link rel="canonical" href="{url}">' in html
    assert f'<meta property="og:url" content="{url}">' in html

    html = client.get(f"/asset/{nameless.id}", headers=headers).get_data(as_text=True)
    assert f'<link rel="canonical" href="https://herniarchiv.cz/inventory/asset/{nameless.id}">' in html


def test_asset_details_canonical_url_without_haweb(client: FlaskClient, db_session):
    asset = Asset(organization_id=1, category=AssetCategory.game, name="PMD 85-2")
    db_session.add(asset)
    db_session.commit()

    html = client.get(f"/asset/{asset.id}").get_data(as_text=True)
    assert f'<link rel="canonical" href="http://localhost/asset/{asset.id}-pmd-85-2">' in html
