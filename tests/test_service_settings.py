from pylinac_imageqa.settings import normalize


def test_events_default_off():
    data = normalize({})
    assert data["Events"] == {
        "email": "",
        "webhook_url": "",
        "error": False,
        "service_start": False,
        "service_stop": False,
        "service_crash": False,
    }


def test_events_are_kept():
    data = normalize(
        {
            "Events": {
                "email": " oncall@hospital.edu ",
                "webhook_url": "https://chat.googleapis.com/v1/spaces/AAA/messages",
                "error": "yes",
                "service_start": 1,
                "service_stop": False,
                "service_crash": "on",
            }
        }
    )
    assert data["Events"]["email"] == "oncall@hospital.edu"
    assert data["Events"]["webhook_url"].startswith("https://chat.googleapis.com/")
    assert data["Events"]["error"] is True
    assert data["Events"]["service_start"] is True
    assert data["Events"]["service_stop"] is False
    assert data["Events"]["service_crash"] is True


def test_watch_and_auto_process_default_off():
    data = normalize(
        {
            "Machines": [{"id": "Truebeam", "site": "SBUH"}],
            "Phantoms": [{"id": "QC3", "name": "QC-3", "dim": 2, "auto_process": True}],
        }
    )
    assert data["Machines"][0]["watch"] is False
    assert data["Machines"][0]["auto_process"] == []
    assert "auto_process" not in data["Phantoms"][0]
    assert data["Email"]["port"] == 25
    assert data["Watcher"]["poll_sec"] == 15
    assert data["Watcher"]["import_keep_months"] == 6


def test_auto_process_is_kept_per_machine():
    data = normalize(
        {
            "Machines": [
                {"id": "Truebeam", "site": "SBUH", "auto_process": ["QC3", "fc2"]},
                {"id": "Edge", "site": "SBUH", "auto_process": {"CatPhan": True, "QC3": False}},
            ],
            "Phantoms": [
                {"id": "QC3", "dim": 2},
                {"id": "FC2MV", "dim": 2},
                {"id": "CatPhan", "dim": 3},
            ],
            "Email": {"from_user": "qa", "domain": "hospital.edu", "host": "smtp.local", "port": "25"},
            "Watcher": {"poll_sec": "30"},
        }
    )
    by_id = {machine["id"]: machine for machine in data["Machines"]}
    assert by_id["Truebeam"]["auto_process"] == ["QC3", "FC2MV"]
    assert by_id["Edge"]["auto_process"] == ["CatPhan"]
    assert data["Email"]["host"] == "smtp.local"
    assert data["Watcher"]["poll_sec"] == 30
    assert data["Watcher"]["import_keep_months"] == 6
    kept = normalize({"Watcher": {"import_keep_months": 0}})
    assert kept["Watcher"]["import_keep_months"] == 0
    reset = normalize({"Watcher": {"import_keep_months": -3}})
    assert reset["Watcher"]["import_keep_months"] == 6
