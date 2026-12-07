def test_legal_pages_are_public(client):
    for path, text in (("/privacy", "Privacy Policy"), ("/terms", "Terms of Service"), ("/data-deletion", "deletion")):
        r = client.get(path)
        assert r.status_code == 200 and text in r.text and "info@hair2hair.in" in r.text
