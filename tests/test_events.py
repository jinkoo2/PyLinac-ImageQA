import json
from io import BytesIO

from pylinac_imageqa.events import event_addresses, notify_event


def _settings(**events):
    base = {
        "email": "oncall@hospital.edu",
        "webhook_url": "https://chat.example/hook",
        "error": True,
        "service_start": True,
        "service_stop": False,
        "service_crash": True,
    }
    base.update(events)
    return {
        "Email": {"from_user": "qa", "domain": "hospital.edu", "host": "smtp.local", "port": 25},
        "Events": base,
    }


def test_event_addresses_skip_blank_and_duplicates():
    settings = _settings(email="oncall@hospital.edu, bad, oncall@hospital.edu; other@hospital.edu")
    assert event_addresses(settings) == ["oncall@hospital.edu", "other@hospital.edu"]


def test_disabled_event_is_not_sent(monkeypatch):
    monkeypatch.setattr("pylinac_imageqa.events._recent_errors", {})
    calls = []
    monkeypatch.setattr("pylinac_imageqa.events._send_email", lambda *args: calls.append(args))
    monkeypatch.setattr("pylinac_imageqa.events._post_webhook", lambda *args: calls.append(args))
    notify_event(_settings(service_stop=False), "service_stop", "The import watcher has stopped.")
    assert calls == []


def test_enabled_event_sends_email_and_webhook(monkeypatch):
    monkeypatch.setattr("pylinac_imageqa.events._recent_errors", {})
    sent = {}

    def send_email(_settings, addresses, title, text):
        sent["email"] = (addresses, title, text)

    def post(url, text):
        sent["webhook"] = (url, text)

    monkeypatch.setattr("pylinac_imageqa.events._send_email", send_email)
    monkeypatch.setattr("pylinac_imageqa.events._post_webhook", post)
    notify_event(_settings(), "service_start", "The import watcher is running.")
    assert sent["email"][0] == ["oncall@hospital.edu"]
    assert sent["email"][1] == "Service started"
    assert "The import watcher is running." in sent["email"][2]
    assert sent["webhook"][0] == "https://chat.example/hook"
    assert "The import watcher is running." in sent["webhook"][1]


def test_webhook_posts_a_text_message(monkeypatch):
    monkeypatch.setattr("pylinac_imageqa.events._recent_errors", {})
    captured = {}

    class Response(BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def urlopen(request, timeout=15):
        captured["url"] = request.full_url
        captured["body"] = json.loads(request.data.decode("utf-8"))
        captured["timeout"] = timeout
        return Response(b"ok")

    monkeypatch.setattr("pylinac_imageqa.events.urllib.request.urlopen", urlopen)
    notify_event(_settings(email=""), "error", "Analysis failed", "disk full")
    assert captured["url"] == "https://chat.example/hook"
    assert captured["body"]["text"].startswith("ImageQA ")
    assert "Analysis failed" in captured["body"]["text"]
    assert "disk full" in captured["body"]["text"]


def test_repeated_error_is_sent_once(monkeypatch):
    monkeypatch.setattr("pylinac_imageqa.events._recent_errors", {})
    calls = []
    monkeypatch.setattr("pylinac_imageqa.events._send_email", lambda *args: calls.append("email"))
    monkeypatch.setattr("pylinac_imageqa.events._post_webhook", lambda *args: calls.append("hook"))
    notify_event(_settings(), "error", "Analysis failed", "disk full")
    notify_event(_settings(), "error", "Analysis failed", "disk full")
    assert calls == ["email", "hook"]
