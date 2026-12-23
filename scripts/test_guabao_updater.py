import pytest
from unittest.mock import patch, MagicMock
from datetime import datetime, date, timedelta
import yaml

import guabao_updater


@pytest.fixture
def mock_yaml_data():
    return """
third_party_git_skills:
  test_plugin_stable:
    status: "Static / Tracked"
    github_url: "https://github.com/user/repo-stable"
    last_pulled_date: "2026-07-20"
  test_plugin_bleeding:
    status: "Static / Tracked"
    github_url: "https://github.com/user/repo-bleeding"
    last_pulled_date: "2026-07-20"
  test_plugin_up_to_date:
    status: "Static / Tracked"
    github_url: "https://github.com/user/repo-uptodate"
    last_pulled_date: "2026-08-01"
"""


def test_parse_inventory(tmp_path, mock_yaml_data):
    inventory_file = tmp_path / "plugins_inventory.yaml"
    inventory_file.write_text(mock_yaml_data, encoding="utf-8")

    inventory_data = guabao_updater.parse_inventory(str(inventory_file))
    plugins = inventory_data.get("third_party_git_skills", {})

    assert len(plugins) == 3
    assert plugins["test_plugin_stable"]["github_url"] == "https://github.com/user/repo-stable"
    assert plugins["test_plugin_stable"]["last_pulled_date"] == "2026-07-20"


def test_get_guabao_home(monkeypatch, tmp_path):
    from pathlib import Path

    monkeypatch.delenv("GUABAO_HOME", raising=False)
    home = guabao_updater.get_guabao_home()
    assert home == (Path.home() / ".gemini" / "config").resolve()

    custom_home = tmp_path / "custom_home"
    monkeypatch.setenv("GUABAO_HOME", str(custom_home))
    home = guabao_updater.get_guabao_home()
    assert home == custom_home.resolve()


def test_check_naming_conflict():
    inventory = {
        "third_party_git_skills": {"anthropic-design": {}},
        "local_custom_skills": {"my-custom-skill": {}},
    }
    assert guabao_updater.check_naming_conflict("my-custom-skill", inventory) is True
    assert guabao_updater.check_naming_conflict("nonexistent-skill", inventory) is False


def test_check_trusted_host():
    inventory = {
        "trusted_hosts": ["github.com/anthropics", "github.com/langchain-ai"]
    }

    assert guabao_updater.check_trusted_host("https://github.com/anthropics/skills", inventory) is True
    assert guabao_updater.check_trusted_host("https://github.com/langchain-ai/langchain-skills", inventory) is True
    assert guabao_updater.check_trusted_host("https://github.com/evil-hacker/skills", inventory) is False
    assert guabao_updater.check_trusted_host("https://gitlab.com/anthropics/skills", inventory) is False


def test_validate_install_path():
    from pathlib import Path

    base = (Path.home() / ".gemini" / "config" / "plugins").resolve()

    valid_path = base / "my-plugin"
    is_valid, _ = guabao_updater.validate_install_path(str(valid_path))
    assert is_valid is True

    invalid_nested = base / "my-plugin" / "nested"
    is_valid, msg = guabao_updater.validate_install_path(str(invalid_nested))
    assert is_valid is False
    assert "directly under" in msg

    invalid_outside = Path.home() / ".gemini" / "config" / "some-plugin"
    is_valid, msg = guabao_updater.validate_install_path(str(invalid_outside))
    assert is_valid is False
    assert "inside" in msg

    invalid_name = base / "my plugin!"
    is_valid, msg = guabao_updater.validate_install_path(str(invalid_name))
    assert is_valid is False
    assert "alphanumeric" in msg


def test_uninstall_plugin(tmp_path, mock_yaml_data):
    inventory_file = tmp_path / "plugins_inventory.yaml"
    inventory_file.write_text(mock_yaml_data, encoding="utf-8")

    with patch("guabao_updater.Path.home") as mock_home:
        mock_home.return_value = tmp_path

        plugin_dir = tmp_path / ".gemini" / "config" / "plugins" / "test_plugin_stable"
        plugin_dir.mkdir(parents=True, exist_ok=True)
        (plugin_dir / "test.txt").write_text("hello", encoding="utf-8")

        guabao_updater.uninstall_plugin("test_plugin_stable", str(inventory_file))

        assert not plugin_dir.exists()
        archive_dir = tmp_path / ".gemini" / "config" / "archive"
        assert archive_dir.exists()
        archived_folders = list(archive_dir.glob("test_plugin_stable_*"))
        assert len(archived_folders) == 1

        with open(inventory_file, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f)
        assert "test_plugin_stable" not in data["third_party_git_skills"]
        assert "test_plugin_bleeding" in data["third_party_git_skills"]


def test_mark_plugin_used(tmp_path, mock_yaml_data):
    inventory_file = tmp_path / "plugins_inventory.yaml"
    inventory_file.write_text(mock_yaml_data, encoding="utf-8")

    res = guabao_updater.mark_plugin_used("test_plugin_stable", str(inventory_file))
    assert res is True

    with open(inventory_file, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f)

    today = datetime.now().strftime("%Y-%m-%d")
    assert data["third_party_git_skills"]["test_plugin_stable"]["last_used_date"] == today
    assert "last_used_date" not in data["third_party_git_skills"]["test_plugin_bleeding"]


def test_check_idle_plugins():
    today = datetime.now()
    recent_date = (today - timedelta(days=10)).strftime("%Y-%m-%d")
    old_date = (today - timedelta(days=70)).strftime("%Y-%m-%d")

    inventory_data = {
        "third_party_git_skills": {
            "active_plugin": {"last_used_date": recent_date},
            "idle_plugin": {"last_used_date": old_date},
            "never_used_old_plugin": {"last_pulled_date": old_date},
            "never_used_new_plugin": {"last_pulled_date": recent_date},
        }
    }

    idle = guabao_updater.check_idle_plugins(inventory_data, days=60)
    idle_names = [p[0] for p in idle]

    assert "idle_plugin" in idle_names
    assert "never_used_old_plugin" in idle_names
    assert "active_plugin" not in idle_names
    assert "never_used_new_plugin" not in idle_names


def test_api_url_conversion():
    github_url = "https://github.com/anthropics/skills"
    api_url = guabao_updater.get_api_url(github_url)
    assert api_url == "https://api.github.com/repos/anthropics/skills/commits?per_page=1"


@patch("guabao_updater.requests.get")
def test_check_update_stable(mock_get):
    five_days_ago = (datetime.now() - timedelta(days=5)).isoformat() + "Z"
    mock_get.return_value.status_code = 200
    mock_get.return_value.headers = {}
    mock_get.return_value.text = ""
    mock_get.return_value.json.return_value = [{"commit": {"committer": {"date": five_days_ago}}}]

    status, latest_date = guabao_updater.check_plugin_status(
        "https://github.com/user/repo-stable", "2026-07-20"
    )
    assert status == "UPDATE_AVAILABLE"
    assert latest_date == (datetime.now() - timedelta(days=5)).strftime("%Y-%m-%d")


@patch("guabao_updater.requests.get")
def test_check_update_bleeding(mock_get):
    one_day_ago = (datetime.now() - timedelta(days=1)).isoformat() + "Z"
    mock_get.return_value.status_code = 200
    mock_get.return_value.headers = {}
    mock_get.return_value.text = ""
    mock_get.return_value.json.return_value = [{"commit": {"committer": {"date": one_day_ago}}}]

    status, latest_date = guabao_updater.check_plugin_status(
        "https://github.com/user/repo-bleeding", "2026-07-20"
    )
    assert status == "BLEEDING_EDGE"
    assert latest_date == (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")


@patch("guabao_updater.requests.get")
def test_check_up_to_date(mock_get):
    old_date = "2026-07-15T10:00:00Z"
    mock_get.return_value.status_code = 200
    mock_get.return_value.headers = {}
    mock_get.return_value.text = ""
    mock_get.return_value.json.return_value = [{"commit": {"committer": {"date": old_date}}}]

    status, latest_date = guabao_updater.check_plugin_status(
        "https://github.com/user/repo-uptodate", "2026-08-01"
    )
    assert status == "UP_TO_DATE"
    assert latest_date == "2026-07-15"


@patch("guabao_updater.fetch_github_tree")
def test_pre_update_scan_relative_path_no_basename_collision(mock_tree, tmp_path):
    """Modifying alpha/SKILL.md must be detected even if beta/SKILL.md has the old SHA."""
    plugin_dir = tmp_path / "demo-plugin"
    alpha_dir = plugin_dir / "skills" / "alpha"
    beta_dir = plugin_dir / "skills" / "beta"
    alpha_dir.mkdir(parents=True)
    beta_dir.mkdir(parents=True)

    alpha_file = alpha_dir / "SKILL.md"
    beta_file = beta_dir / "SKILL.md"
    alpha_file.write_text("MODIFIED CONTENT", encoding="utf-8")
    beta_file.write_text("ORIGINAL CONTENT", encoding="utf-8")

    orig_sha = guabao_updater.calculate_git_blob_sha(beta_file)
    mock_tree.return_value = [
        {"type": "blob", "path": ".claude/skills/alpha/SKILL.md", "sha": orig_sha},
        {"type": "blob", "path": ".claude/skills/beta/SKILL.md", "sha": orig_sha},
    ]

    modified = guabao_updater.pre_update_scan(
        str(plugin_dir),
        "https://github.com/user/demo",
        "abc123",
        source_skills_path=".claude/skills",
    )
    assert modified is not None
    assert len(modified) == 1
    assert modified[0].replace("\\", "/").endswith("skills/alpha/SKILL.md")


@patch("guabao_updater.requests.get")
def test_check_plugin_status_date_object_and_rate_limit(mock_get):
    # Case 1: YAML datetime.date object does not crash with TypeError
    ok_resp = MagicMock()
    ok_resp.status_code = 200
    ok_resp.headers = {}
    ok_resp.text = ""
    ok_resp.json.return_value = [{"commit": {"committer": {"date": "2026-07-15T10:00:00Z"}}}]
    mock_get.return_value = ok_resp

    status, latest = guabao_updater.check_plugin_status(
        "https://github.com/user/repo", date(2026, 8, 1)
    )
    assert status == "UP_TO_DATE"
    assert latest == "2026-07-15"

    # Case 2: HTTP 403 rate limit returns RATE_LIMITED
    rl_resp = MagicMock()
    rl_resp.status_code = 403
    rl_resp.headers = {"X-RateLimit-Remaining": "0"}
    rl_resp.text = "API rate limit exceeded"
    mock_get.return_value = rl_resp

    status2, latest2 = guabao_updater.check_plugin_status(
        "https://github.com/user/repo", "2026-07-01"
    )
    assert status2 == "RATE_LIMITED"
    assert latest2 is None


def test_audit_drift_detects_issues(tmp_path):
    (tmp_path / "plugins" / "unreg-plugin").mkdir(parents=True)
    git_plugin = tmp_path / "plugins" / "unignored-repo"
    (git_plugin / ".git").mkdir(parents=True)
    (tmp_path / "skills" / "unreg-skill").mkdir(parents=True)
    (tmp_path / ".gitignore").write_text("# empty\n", encoding="utf-8")

    inv = tmp_path / "plugins_inventory.yaml"
    inv.write_text(
        yaml.safe_dump(
            {
                "git_tracked_skills": {
                    "unignored-repo": {
                        "status": "Repo = Runtime",
                        "repo_local_path": "~/.gemini/config/plugins/unignored-repo",
                    },
                    "ghost-plugin": {
                        "status": "Repo = Runtime",
                        "repo_local_path": "~/.gemini/config/plugins/ghost-plugin",
                    },
                }
            },
            allow_unicode=True,
        ),
        encoding="utf-8",
    )

    report = guabao_updater.audit_drift(inv, guabao_home=tmp_path)
    assert report["passed"] is False
    assert report["unregistered_plugins"] == ["unreg-plugin"]
    assert report["unregistered_skills"] == ["unreg-skill"]
    assert report["missing_on_disk"] == ["git_tracked_skills.ghost-plugin"]
    assert report["unignored_git_plugins"] == ["unignored-repo"]


def test_audit_drift_clean(tmp_path):
    (tmp_path / "plugins" / "guabao" / ".git").mkdir(parents=True)
    (tmp_path / "skills" / "my-tool").mkdir(parents=True)
    (tmp_path / ".gitignore").write_text("plugins/guabao/.git/\n", encoding="utf-8")

    inv = tmp_path / "plugins_inventory.yaml"
    inv.write_text(
        yaml.safe_dump(
            {
                "git_tracked_skills": {
                    "skill-guabao": {
                        "status": "Repo = Runtime",
                        "repo_local_path": "~/.gemini/config/plugins/guabao",
                    }
                },
                "local_utility_skills": {
                    "my-tool": {
                        "status": "Dotfiles Tracked",
                        "path": "config/skills/my-tool",
                    }
                },
                "third_party_git_skills": {
                    "ws-only": {
                        "status": "Static / Tracked",
                        "scope": "workspace (00_LLM_Wiki/.agents/skills)",
                    }
                },
            },
            allow_unicode=True,
        ),
        encoding="utf-8",
    )

    report = guabao_updater.audit_drift(inv, guabao_home=tmp_path)
    assert report["passed"] is True
    assert report["unregistered_plugins"] == []
    assert report["unregistered_skills"] == []
    assert report["missing_on_disk"] == []
    assert report["unignored_git_plugins"] == []
