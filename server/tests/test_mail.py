import httpx
import pytest

from showhow import db, mail

URL = "https://script.google.com/macros/s/AKfycb_x-1/exec"


@pytest.fixture
def google(monkeypatch):
    """Stands in for the deployed script and records what it was asked to send."""
    mail.tests.hits.clear()
    sent, answer = [], {"ok": True}

    def post(url, content, **_):
        sent.append({"url": url, **mail.json.loads(content)})
        return httpx.Response(200, **({"text": answer["html"]} if "html" in answer else {"json": answer}))
    monkeypatch.setattr(mail.httpx, "post", post)
    return sent, answer


@pytest.fixture
def connected(admin):
    assert admin.put("/api/admin/email", json={"enabled": True, "url": URL}).status_code == 200


def test_people_choose_email_for_themselves(connected, member, google, ready):
    sent, _ = google
    me = member.get("/api/session").json()["user"]
    assert me["email_notify"] is False
    assert not mail.notify(me["id"], "ready", "Your guide is ready", "", ready) and not sent
    assert member.put("/api/me/email-notifications", json={"on": True}).status_code == 200
    db.run("UPDATE recordings SET title='Add <b>rows</b> & save' WHERE id=?", ready)
    assert mail.notify(me["id"], "ready", "Your guide is ready", "", ready)
    m = sent[0]
    assert m["to"] == me["email"] and m["url"] == URL and m["key"] and m["images"]["logo"]
    assert "Add &lt;b&gt;rows&lt;/b&gt; &amp; save" in m["html"] and "{{" not in m["html"]
    assert f"/r/{ready}" in m["html"] and f"/r/{ready}" in m["text"]
    assert mail.notify(me["id"], "failed", "Your guide needs attention", "Add: No picture", ready)
    assert "couldn't finish" in sent[1]["text"]


def test_email_needs_setup_and_only_google_scripts_are_accepted(admin, member):
    assert member.put("/api/me/email-notifications", json={"on": True}).status_code == 409
    assert member.get("/api/admin/email").status_code == 403
    for bad in ("", "http://script.google.com/macros/s/x/exec", "https://10.0.0.1/macros/s/x/exec",
                "https://script.google.com.example.com/macros/s/x/exec", URL + "?a=b"):
        assert admin.put("/api/admin/email", json={"enabled": True, "url": bad}).status_code == 400
    first, again = (admin.get("/api/admin/email").json()["script"] for _ in range(2))
    assert first == again and "__KEY__" not in first


def test_problems_are_explained_and_never_raised(connected, member, google):
    _, answer = google
    member.put("/api/me/email-notifications", json={"on": True})
    answer.update(ok=False, error="wrong key")
    r = member.post("/api/me/email-notifications/test")
    assert r.status_code == 502 and "different key" in r.json()["detail"]
    answer["html"] = "<html>Sign in</html>"
    assert "Anyone" in member.post("/api/me/email-notifications/test").json()["detail"]
    assert mail.notify(member.get("/api/session").json()["user"]["id"], "ready", "t", "b", None) is False
