# /// script
# requires-python = ">=3.10"
# dependencies = [
#   "pyyaml>=6.0",
#   "requests>=2.31",
# ]
# ///
import argparse
import hashlib
import os
import re
import shutil
import sys
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlparse

try:
    import requests
    import yaml
except ImportError as exc:
    missing = exc.name or "pyyaml/requests"
    sys.stderr.write(
        f"缺少必要套件 `{missing}`。\n"
        f"建議直接用 uv 執行（免手動裝套件）：\n"
        f"  uv run \"{Path(__file__).resolve()}\"\n"
        f"或手動安裝：pip install pyyaml requests\n"
    )
    raise SystemExit(1)

REQUEST_TIMEOUT = 15
DEFAULT_INVENTORY_CATEGORIES = (
    "git_tracked_skills",
    "local_utility_skills",
    "third_party_git_skills",
    "system_bundled_skills",
)


def get_guabao_home():
    """Return the base config directory for GuaBao.
    Uses GUABAO_HOME if set, otherwise defaults to ~/.gemini/config/"""
    env_home = os.environ.get("GUABAO_HOME")
    if env_home:
        return Path(env_home).resolve()
    return (Path.home() / ".gemini" / "config").resolve()


def _github_headers():
    headers = {"User-Agent": "GuaBao-Updater"}
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def _is_rate_limited(response):
    if response.status_code != 403:
        return False
    remaining = response.headers.get("X-RateLimit-Remaining")
    if remaining == "0":
        return True
    return "rate limit" in (response.text or "").lower()


def parse_inventory(filepath):
    with open(filepath, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f)
    return data or {}


def _save_inventory(filepath, data):
    with open(filepath, "w", encoding="utf-8") as f:
        yaml.dump(
            data,
            f,
            allow_unicode=True,
            default_flow_style=False,
            sort_keys=False,
        )


def check_trusted_host(github_url, inventory_data):
    """Check if the github_url belongs to a trusted host."""
    trusted_hosts = inventory_data.get("trusted_hosts", [])

    try:
        parsed = urlparse(github_url)
        path_parts = parsed.path.strip("/").split("/")
        if len(path_parts) >= 1:
            domain = parsed.netloc
            owner = path_parts[0]
            host_str = f"{domain}/{owner}"
            return host_str in trusted_hosts
    except Exception:
        pass
    return False


def mark_plugin_used(plugin_name, inventory_path):
    """Update the last_used_date for a plugin to today."""
    inventory_path = Path(inventory_path).resolve()
    try:
        data = parse_inventory(inventory_path)

        updated = False
        today = datetime.now().strftime("%Y-%m-%d")
        for category, plugins in data.items():
            if isinstance(plugins, dict) and plugin_name in plugins:
                plugins[plugin_name]["last_used_date"] = today
                updated = True

        if updated:
            _save_inventory(inventory_path, data)
            return True
    except Exception:
        pass
    return False


def check_idle_plugins(inventory_data, days=60):
    """Return a list of plugins that haven't been used in `days` days."""
    idle_plugins = []
    threshold_date = datetime.now() - timedelta(days=days)

    for category, plugins in inventory_data.items():
        if not isinstance(plugins, dict):
            continue
        for name, info in plugins.items():
            if category in ["system_bundled_skills"] or not isinstance(info, dict):
                continue

            last_used = info.get("last_used_date")
            if last_used:
                try:
                    used_date = datetime.strptime(str(last_used), "%Y-%m-%d")
                    if used_date < threshold_date:
                        idle_plugins.append((name, str(last_used)))
                except ValueError:
                    pass
            else:
                last_pulled = info.get("last_pulled_date") or info.get("last_updated")
                if last_pulled:
                    try:
                        pulled_date = datetime.strptime(str(last_pulled), "%Y-%m-%d")
                        if pulled_date < threshold_date:
                            idle_plugins.append(
                                (name, f"Never used (Pulled: {last_pulled})")
                            )
                    except ValueError:
                        pass

    return idle_plugins


def check_naming_conflict(skill_name, inventory):
    """Check if the plugin name already exists in any category."""
    for category, plugins in inventory.items():
        if isinstance(plugins, dict) and skill_name in plugins:
            return True
    return False


def calculate_git_blob_sha(filepath):
    """Calculate the git blob SHA1 of a file."""
    try:
        with open(filepath, "rb") as f:
            content = f.read()
    except Exception:
        return None
    # Handle Windows CRLF -> LF conversion for git blob SHA
    content = content.replace(b"\r\n", b"\n")
    blob = f"blob {len(content)}\0".encode("utf-8") + content
    return hashlib.sha1(blob).hexdigest()


def fetch_github_tree(github_url, commit_sha):
    """Fetch the git tree of a commit. Returns list of tree entries, or None on failure."""
    parts = github_url.rstrip("/").split("/")
    owner, repo = parts[-2], parts[-1]
    if repo.endswith(".git"):
        repo = repo[:-4]
    api_url = (
        f"https://api.github.com/repos/{owner}/{repo}/git/trees/{commit_sha}?recursive=1"
    )
    try:
        response = requests.get(
            api_url, headers=_github_headers(), timeout=REQUEST_TIMEOUT
        )
    except requests.RequestException:
        return None
    if response.status_code == 200:
        return response.json().get("tree", [])
    return None


def pre_update_scan(plugin_dir, github_url, commit_sha, source_skills_path=None):
    """Scan local plugin directory against remote github tree using relative paths.

    Comparing normalized POSIX relative paths prevents basename collisions when
    multiple subdirectories contain identically named files (e.g. SKILL.md, README.md).

    If source_skills_path is provided (e.g. '.claude/skills', 'config/skills', 'skills'),
    remote files under that prefix are mapped relative to local 'skills/'.

    Returns list of modified file paths, or None on failure.
    """
    tree = fetch_github_tree(github_url, commit_sha)
    if not tree:
        return None

    remote_prefix = None
    if source_skills_path:
        cleaned = source_skills_path.replace("\\", "/").strip("/")
        if cleaned:
            remote_prefix = cleaned + "/"

    remote_shas = {}
    for item in tree:
        if item.get("type") != "blob":
            continue
        remote_path = item["path"].replace("\\", "/").lstrip("/")

        if remote_prefix:
            if remote_path.startswith(remote_prefix):
                rel_key = remote_path[len(remote_prefix) :]
            else:
                continue
        else:
            rel_key = remote_path

        remote_shas[rel_key] = item["sha"]

    modified_files = []
    if not os.path.exists(plugin_dir):
        return []

    local_scan_dir = plugin_dir
    if remote_prefix:
        local_skills_dir = os.path.join(plugin_dir, "skills")
        if os.path.exists(local_skills_dir):
            local_scan_dir = local_skills_dir

    for root, dirs, files in os.walk(local_scan_dir):
        dirs[:] = [d for d in dirs if d not in (".git", "__pycache__")]
        for file in files:
            if file == ".DS_Store" or file.endswith(".pyc"):
                continue

            local_path = os.path.join(root, file)
            rel_key = os.path.relpath(local_path, local_scan_dir).replace("\\", "/")

            if rel_key in remote_shas:
                local_sha = calculate_git_blob_sha(local_path)
                if local_sha != remote_shas[rel_key]:
                    modified_files.append(local_path)

    return modified_files


def validate_install_path(target_path):
    """Validate if the given path is a valid installation path for a plugin."""
    target = Path(target_path).resolve()
    base_plugins = get_guabao_home() / "plugins"

    if base_plugins not in target.parents:
        return False, f"Target path must be inside {base_plugins}"

    if target.parent != base_plugins:
        return False, "Target path must be directly under the plugins/ directory."

    plugin_name = target.name
    if not re.match(r"^[\w\-]+$", plugin_name):
        return (
            False,
            "Plugin name can only contain alphanumeric characters, hyphens, and underscores.",
        )

    return True, "Valid path"


def uninstall_plugin(plugin_name, inventory_path):
    """Safely uninstall a plugin by archiving it and removing from inventory."""
    inventory_path = Path(inventory_path).resolve()
    base_plugins = get_guabao_home() / "plugins"
    archive_dir = get_guabao_home() / "archive"

    plugin_dir = base_plugins / plugin_name

    if plugin_dir.exists():
        archive_dir.mkdir(parents=True, exist_ok=True)
        date_suffix = datetime.now().strftime("%Y%m%d_%H%M%S")
        archived_path = archive_dir / f"{plugin_name}_{date_suffix}"
        shutil.move(str(plugin_dir), str(archived_path))
        print(f"📦 已將外掛資料夾封存至: {archived_path}")
    else:
        print(f"⚠️ 找不到外掛資料夾: {plugin_dir}，僅清除註冊紀錄。")

    try:
        data = parse_inventory(inventory_path)

        removed = False
        for category in list(data.keys()):
            if isinstance(data[category], dict) and plugin_name in data[category]:
                del data[category][plugin_name]
                removed = True

        if removed:
            _save_inventory(inventory_path, data)
            print(f"🗑️ 已從註冊表中移除 `{plugin_name}`。")
    except Exception as e:
        print(f"⚠️ 處理註冊表時發生錯誤: {e}")

    print("\n🚨 【重要提醒】 🚨")
    print("請務必檢查你的全域設定檔 (如 `AGENTS.md` 或其他系統提示詞) 中，")
    print(
        f"是否還有殘留指向 `{plugin_name}` 的觸發規則或路由！如果有，請記得手動刪除以避免 AI 發生混淆。"
    )


def bump_plugin_version(plugin_name, inventory_path):
    """Update last_updated/last_pulled_date to today for a tracked plugin."""
    inventory_path = Path(inventory_path).resolve()
    try:
        data = parse_inventory(inventory_path)

        updated = False
        today = datetime.now().strftime("%Y-%m-%d")

        for cat in ("git_tracked_skills", "local_utility_skills"):
            if cat in data and isinstance(data[cat], dict) and plugin_name in data[cat]:
                data[cat][plugin_name]["last_updated"] = today
                updated = True

        if (
            "third_party_git_skills" in data
            and isinstance(data["third_party_git_skills"], dict)
            and plugin_name in data["third_party_git_skills"]
        ):
            data["third_party_git_skills"][plugin_name]["last_pulled_date"] = today
            updated = True

        if updated:
            _save_inventory(inventory_path, data)
            print(f"✅ 已成功將外掛 `{plugin_name}` 的更新日期同步為 {today}！")
            return True
        else:
            print(f"⚠️ 找不到外掛 `{plugin_name}`，請確認名稱是否正確。")
            return False
    except Exception as e:
        print(f"⚠️ 處理註冊表時發生錯誤: {e}")
        return False


def _extract_leaf_name(path_str):
    """Extract folder leaf name from a repo_local_path or path field."""
    if not path_str or not isinstance(path_str, str):
        return None
    # Strip trailing parenthetical notes like "（Claude 端以 junction...）"
    cleaned = re.split(r"[（(]", path_str, maxsplit=1)[0].strip()
    cleaned = cleaned.replace("\\", "/").rstrip("/")
    if not cleaned:
        return None
    return cleaned.split("/")[-1]


def _load_gitignore_lines(guabao_home):
    gi_path = Path(guabao_home) / ".gitignore"
    if not gi_path.exists():
        return set()
    lines = set()
    for raw in gi_path.read_text(encoding="utf-8", errors="replace").splitlines():
        s = raw.strip()
        if s and not s.startswith("#"):
            lines.add(s)
    return lines


def audit_drift(inventory_path, guabao_home=None):
    """Compare plugins_inventory.yaml against actual plugins/, skills/, and .gitignore.

    Returns dict with:
      - unregistered_plugins: folders in plugins/ missing from inventory
      - unregistered_skills: folders in skills/ missing from inventory
      - missing_on_disk: registered entries missing from both plugins/ and skills/
      - unignored_git_plugins: plugins/* with .git missing from outer .gitignore
      - passed: True when all four lists are empty
    """
    home = Path(guabao_home).resolve() if guabao_home else get_guabao_home()
    data = parse_inventory(inventory_path)

    plugins_dir = home / "plugins"
    skills_dir = home / "skills"

    disk_plugins = (
        sorted(p.name for p in plugins_dir.iterdir() if p.is_dir())
        if plugins_dir.exists()
        else []
    )
    disk_skills = (
        sorted(s.name for s in skills_dir.iterdir() if s.is_dir())
        if skills_dir.exists()
        else []
    )
    disk_all = set(disk_plugins) | set(disk_skills)

    registered_names = set()
    missing_on_disk = []

    for cat in DEFAULT_INVENTORY_CATEGORIES:
        entries = data.get(cat)
        if not isinstance(entries, dict):
            continue
        for key, info in entries.items():
            registered_names.add(key)
            candidates = {key}
            if isinstance(info, dict):
                for field in ("repo_local_path", "path"):
                    leaf = _extract_leaf_name(info.get(field))
                    if leaf:
                        registered_names.add(leaf)
                        candidates.add(leaf)

                scope = str(info.get("scope", "")).lower()
                status = str(info.get("status", "")).lower()
                if "workspace" in scope or "archived" in status or "sunset" in status:
                    continue

            if not (candidates & disk_all):
                missing_on_disk.append(f"{cat}.{key}")

    unregistered_plugins = [p for p in disk_plugins if p not in registered_names]
    unregistered_skills = [s for s in disk_skills if s not in registered_names]

    gitignore_lines = _load_gitignore_lines(home)
    unignored_git_plugins = []
    for pname in disk_plugins:
        if (plugins_dir / pname / ".git").exists():
            accepted = {
                f"plugins/{pname}/",
                f"plugins/{pname}",
                f"plugins/{pname}/.git/",
                f"plugins/{pname}/.git",
                f"/plugins/{pname}/",
                f"/plugins/{pname}/.git/",
            }
            if not (accepted & gitignore_lines):
                unignored_git_plugins.append(pname)

    passed = not (
        unregistered_plugins
        or unregistered_skills
        or missing_on_disk
        or unignored_git_plugins
    )
    return {
        "unregistered_plugins": unregistered_plugins,
        "unregistered_skills": unregistered_skills,
        "missing_on_disk": missing_on_disk,
        "unignored_git_plugins": unignored_git_plugins,
        "passed": passed,
    }


def get_api_url(github_url):
    parts = github_url.rstrip("/").split("/")
    owner, repo = parts[-2], parts[-1]
    if repo.endswith(".git"):
        repo = repo[:-4]
    return f"https://api.github.com/repos/{owner}/{repo}/commits?per_page=1"


def check_plugin_status(github_url, last_pulled_date_str, stable_days=3):
    api_url = get_api_url(github_url)
    try:
        response = requests.get(
            api_url, headers=_github_headers(), timeout=REQUEST_TIMEOUT
        )
    except requests.RequestException:
        return "ERROR", None

    if _is_rate_limited(response):
        return "RATE_LIMITED", None

    if response.status_code != 200:
        return "ERROR", None

    commits = response.json()
    if not commits:
        return "ERROR", None

    latest_commit_date_str = commits[0]["commit"]["committer"]["date"]
    latest_commit_date_str = latest_commit_date_str.replace("Z", "+00:00")
    try:
        latest_commit_date = datetime.fromisoformat(latest_commit_date_str)
    except ValueError:
        return "ERROR", None

    latest_date_only = latest_commit_date.strftime("%Y-%m-%d")

    last_pulled_str = str(last_pulled_date_str)
    last_pulled_date = datetime.strptime(last_pulled_str, "%Y-%m-%d").date()
    latest_date_obj = datetime.strptime(latest_date_only, "%Y-%m-%d").date()

    if latest_date_obj <= last_pulled_date:
        return "UP_TO_DATE", latest_date_only

    now = datetime.now(latest_commit_date.tzinfo)
    age_days = (now - latest_commit_date).days

    if age_days >= stable_days:
        return "UPDATE_AVAILABLE", latest_date_only
    else:
        return "BLEEDING_EDGE", latest_date_only


def _print_drift_report(report):
    status = "PASS" if report["passed"] else "DRIFT DETECTED"
    print("=========================================")
    print(f" GuaBao Drift Audit [{status}]")
    print("=========================================\n")

    sections = (
        ("unregistered_plugins", "未登記於清單的 plugins/"),
        ("unregistered_skills", "未登記於清單的 skills/"),
        ("missing_on_disk", "清單有登記但本機找不到的項目"),
        ("unignored_git_plugins", "含 .git 但未進外層 .gitignore 的外掛"),
    )
    for key, label in sections:
        items = report[key]
        if items:
            print(f"⚠️ {label} ({len(items)}):")
            for item in items:
                print(f"   - {item}")
        else:
            print(f"✅ {label}: 0")
    print()


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(description="GuaBao Plugin Updater & Auditor")
    default_inventory = get_guabao_home() / "plugins_inventory.yaml"
    parser.add_argument(
        "--inventory",
        default=str(default_inventory),
        help="Path to plugins_inventory.yaml",
    )
    parser.add_argument(
        "--bump",
        metavar="PLUGIN_NAME",
        help="Update last_updated/last_pulled_date to today for the specified plugin",
    )
    parser.add_argument(
        "--mark-used",
        metavar="PLUGIN_NAME",
        help="Update last_used_date to today for the specified plugin",
    )
    parser.add_argument(
        "--uninstall",
        metavar="PLUGIN_NAME",
        help="Archive plugin folder to archive/ and remove from inventory",
    )
    parser.add_argument(
        "--idle",
        nargs="?",
        const=60,
        type=int,
        metavar="DAYS",
        help="List plugins idle for at least DAYS days (default: 60)",
    )
    parser.add_argument(
        "--audit-drift",
        action="store_true",
        help="Check drift across plugins/, skills/, plugins_inventory.yaml, and .gitignore",
    )
    args = parser.parse_args()

    if args.bump:
        ok = bump_plugin_version(args.bump, args.inventory)
        sys.exit(0 if ok else 1)

    if args.mark_used:
        ok = mark_plugin_used(args.mark_used, args.inventory)
        if ok:
            print(f"✅ 已將 `{args.mark_used}` 的 last_used_date 更新為今天。")
            sys.exit(0)
        print(f"⚠️ 找不到外掛 `{args.mark_used}`，未更新。")
        sys.exit(1)

    if args.uninstall:
        uninstall_plugin(args.uninstall, args.inventory)
        return

    if args.idle is not None:
        inventory_data = parse_inventory(args.inventory)
        idle = check_idle_plugins(inventory_data, days=args.idle)
        print(f"=========================================")
        print(f" GuaBao Idle Plugins (>= {args.idle} 天)")
        print(f"=========================================\n")
        if not idle:
            print("✅ 目前沒有閒置外掛。")
        else:
            for name, info in idle:
                print(f"  - {name}: {info}")
        return

    if args.audit_drift:
        report = audit_drift(args.inventory)
        _print_drift_report(report)
        sys.exit(0 if report["passed"] else 1)

    print("=========================================")
    print(" GuaBao Updater: 第三方外掛狀態掃描")
    print("=========================================\n")

    try:
        inventory_data = parse_inventory(args.inventory)
        plugins = inventory_data.get("third_party_git_skills", {}) or {}
    except Exception as e:
        print(f"Failed to read inventory: {e}")
        sys.exit(1)

    print(f"Found {len(plugins)} third-party skills to check.\n")

    for name, info in plugins.items():
        github_url = info.get("github_url")
        last_pulled_date = str(info.get("last_pulled_date", "2000-01-01"))

        if not github_url:
            print(f"- {name}: No GitHub URL found, skipping.")
            continue

        print(f"🔍 檢查 {name}...")
        status, latest_date = check_plugin_status(github_url, last_pulled_date)

        if status == "UP_TO_DATE":
            print(f"   ✅ 最新版本 (目前: {last_pulled_date}, 遠端: {latest_date})")
        elif status == "UPDATE_AVAILABLE":
            print(f"   🌟 穩定更新可用！ (目前: {last_pulled_date} -> 遠端: {latest_date})")
            print(f"      [動作建議] 依規範更新並執行 --bump！網址: {github_url}")
        elif status == "BLEEDING_EDGE":
            print(f"   ⚠️ 有新版本但在觀察期內 (目前: {last_pulled_date} -> 遠端: {latest_date})")
            print("      [動作建議] 剛發布不久，建議再等幾天穩定後更新。")
        elif status == "RATE_LIMITED":
            print("   ⚠️ GitHub API 已達未認證限流 (403)。請設定環境變數 GITHUB_TOKEN 後重試。")
        else:
            print("   ❌ 檢查失敗，無法取得 GitHub 資訊。")

        last_pulled_commit = info.get("last_pulled_commit")
        source_skills_path = info.get("source_skills_path")

        plugin_dir = get_guabao_home() / "plugins" / name
        if (
            status in ["UP_TO_DATE", "UPDATE_AVAILABLE", "BLEEDING_EDGE"]
            and last_pulled_commit
        ):
            modified = pre_update_scan(
                plugin_dir,
                github_url,
                last_pulled_commit,
                source_skills_path=source_skills_path,
            )

            if modified is None:
                print(f"   ❌ 無法取得 GitHub tree ({last_pulled_commit})，略過本地 diff 比對。")
            elif modified:
                print("   ⚠️ 警告：偵測到本地檔案有未預期修改，請確認或備份！")
                for m in modified:
                    print(f"      - {m}")
        print()

    print("=========================================")
    print("檢查完畢！")


if __name__ == "__main__":
    main()
