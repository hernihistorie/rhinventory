import pytest
from flask.testing import FlaskClient

from rhinventory.models.asset_attributes import Medium, Packaging, Platform
from rhinventory.models.computers import HardwareType


@pytest.mark.parametrize("model,endpoint", [
    (Platform, "platform"), (Medium, "medium"), (Packaging, "packaging"), (HardwareType, "hardwaretype"),
])
def test_edit_translation_in_list(client: FlaskClient, db_session, model, endpoint: str):
    obj = model(name="Casette", **({"slug": "casette"} if model is Platform else {}))
    db_session.add(obj)
    db_session.commit()

    page = client.get(f"/{endpoint}/").get_data(as_text=True)
    assert "Casette" in page
    assert 'data-role="x-editable"' in page

    response = client.post(f"/{endpoint}/ajax/update/",
                           data={"list_form_pk": obj.id, "name_cs": "Kazeta"})
    assert response.status_code == 200

    db_session.expire_all()
    obj = db_session.get(model, obj.id)
    assert obj.name_cs == "Kazeta"
    assert obj.name == "Casette"


def test_read_only_user_cannot_edit_in_list(client: FlaskClient, db_session, read_only_user):
    medium = Medium(name="Casette")
    db_session.add(medium)
    db_session.commit()

    page = client.get("/medium/").get_data(as_text=True)
    assert "Casette" in page
    assert 'data-role="x-editable"' not in page

    response = client.post("/medium/ajax/update/",
                           data={"list_form_pk": medium.id, "name_cs": "Kazeta"})
    assert response.status_code == 403

    db_session.expire_all()
    assert db_session.get(Medium, medium.id).name_cs is None
