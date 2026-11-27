from pylinac_imageqa.users import machines_for_profile, report_recipients, save_user_profile, suggested_email


SETTINGS = {
    "Machines": [
        {"id": "Truebeam", "name": "TrueBeam", "site": "SBUH"},
        {"id": "Edge", "name": "Edge", "site": "SBUH"},
    ]
}


def test_report_goes_to_users_who_listed_the_machine(tmp_path):
    save_user_profile(
        {"id": "physicist", "email": "physicist@hospital.edu", "my_machines": ["Truebeam"]},
        tmp_path,
    )
    save_user_profile(
        {"id": "other", "email": "other@hospital.edu", "my_machines": ["Edge"]},
        tmp_path,
    )
    save_user_profile(
        {"id": "noname", "email": "", "my_machines": ["TrueBeam"]},
        tmp_path,
    )
    assert report_recipients(SETTINGS, "Truebeam", tmp_path) == ["physicist@hospital.edu"]
    assert report_recipients(SETTINGS, "Edge", tmp_path) == ["other@hospital.edu"]


def test_my_machines_are_only_the_ones_the_user_listed():
    profile = {"my_machines": ["Truebeam", "SIL"]}
    found = machines_for_profile(SETTINGS, profile)
    assert [machine["id"] for machine in found] == ["Truebeam"]


def test_blank_email_uses_the_os_user_address():
    assert suggested_email("", "jinkoo.kim@stonybrookmedicine.edu") == "jinkoo.kim@stonybrookmedicine.edu"
    assert suggested_email("mine@hospital.edu", "os@hospital.edu") == "mine@hospital.edu"
    assert suggested_email("", "not-an-email") == ""
