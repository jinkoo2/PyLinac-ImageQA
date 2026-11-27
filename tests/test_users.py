from pylinac_imageqa.users import report_recipients, save_user_profile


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
