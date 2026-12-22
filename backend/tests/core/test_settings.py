from skellyclicker.core.settings import (
    DefaultPaths,
    UserSettings,
    load_settings,
    load_state,
    save_settings,
    save_state,
)


def test_settings_round_trip_and_defaults(tmp_path):
    assert load_settings(tmp_path) == UserSettings()
    s = UserSettings(
        author="philip",
        keybindings={"frame.next": ["KeyD"]},
        default_paths=DefaultPaths(projects_root="/data"),
    )
    save_settings(s, tmp_path)
    assert load_settings(tmp_path) == s


def test_damaged_settings_do_not_stop_the_app(tmp_path):
    (tmp_path / "settings.json").write_text("{not json")
    assert load_settings(tmp_path) == UserSettings()
    assert (tmp_path / "settings.json.bad").exists()


def test_recent_projects(tmp_path):
    state = load_state(tmp_path)
    for p in ["/a", "/b", "/a"]:
        state.note_project_opened(p)
    save_state(state, tmp_path)
    assert load_state(tmp_path).recent_projects == ["/a", "/b"]


def test_single_key_bindings_still_load():
    assert UserSettings.model_validate({"keybindings": {"frame.next": "KeyD"}}).keybindings == {
        "frame.next": ["KeyD"]
    }
