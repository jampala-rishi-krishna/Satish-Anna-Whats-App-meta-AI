def test_legal_pages_are_public(client):
    for path, text in (("/privacy", "Privacy Policy"), ("/terms", "Terms of Service"), ("/data-deletion", "deletion")):
        r = client.get(path)
        assert r.status_code == 200 and text in r.text and "info@hair2hair.in" in r.text


def test_onboard_page_hides_code(client):
    r = client.get("/onboard?code=SECRETCODE123&waba_id=111&phone_number_id=222")
    assert r.status_code == 200 and "connected" in r.text and "SECRETCODE123" not in r.text and "222" in r.text
    r = client.get("/onboard?error=access_denied")
    assert "access_denied" in r.text
