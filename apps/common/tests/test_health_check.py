from django.urls import reverse


def test_health_check_is_public(client):
    response = client.get(reverse("common:health"))

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "data": {
            "service": "animorax-api",
        },
    }
