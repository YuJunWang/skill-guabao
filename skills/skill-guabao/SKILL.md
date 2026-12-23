---
name: skill-guabao
description: Global package manager for Antigravity skills. Must be consulted before modifying any local plugin files to determine the plugin's source and governance model. Includes an auto-updater script to check third-party GitHub skills for stable updates.
---

# GuaBao (掛包) 外掛總管

## 🌟 核心目標與啟動條件
GuaBao 是一個「管理 Skill 的 Skill」。當使用者要求新增、更新、整理或刪除任何第三方/本地外掛包 (Skills) 時，你必須嚴格遵守以下操作規範。
GuaBao 預設管理 `$GUABAO_HOME` 目錄下的外掛 (若未設定 `GUABAO_HOME` 環境變數，則預設為 `~/.gemini/config`)。

- **註冊表位置**：`$GUABAO_HOME/plugins_inventory.yaml`
- **外掛存放目錄**：`$GUABAO_HOME/plugins/`
- **更新檢查腳本**：`$GUABAO_HOME/plugins/guabao/scripts/guabao_updater.py`

## 🍲 GuaBao CLI 與更新檢查 (Updater & Auditor)
腳本已內建 PEP 723 依賴宣告（`pyyaml`、`requests`），建議一律使用 `uv run` 免手動裝套件（若使用原生 `python`，請先 `pip install pyyaml requests`）。
- **穩定期判定**：基於系統安全性，腳本採用「3 天穩定期」機制。當發現最新 commit 時，必須該 commit 發布超過 3 天沒有其他改動，才會建議更新，否則將標示為「觀察期」。
- **更新前防護 (Diff Scan)**：利用 GitHub Tree API 取得 Blob SHA1，**依正規化相對路徑**比對本地檔案（避免不同子目錄同名檔案碰撞漏抓）。若偵測到限流 (HTTP 403)，請設定環境變數 `GITHUB_TOKEN`。
- **常用指令**：

| 用途 | 指令 |
| :--- | :--- |
| 掃描第三方外掛更新與本地修改 | `uv run "$env:USERPROFILE\.gemini\config\plugins\guabao\scripts\guabao_updater.py"` |
| 巡檢註冊表／實體目錄／`.gitignore` 漂移 | `uv run "$env:USERPROFILE\.gemini\config\plugins\guabao\scripts\guabao_updater.py" --audit-drift` |
| 更新指定外掛日期（支援一/二/三類） | `uv run "$env:USERPROFILE\.gemini\config\plugins\guabao\scripts\guabao_updater.py" --bump <name>` |
| 紀錄外掛今日已使用 | `uv run "$env:USERPROFILE\.gemini\config\plugins\guabao\scripts\guabao_updater.py" --mark-used <name>` |
| 查詢閒置外掛（預設 60 天） | `uv run "$env:USERPROFILE\.gemini\config\plugins\guabao\scripts\guabao_updater.py" --idle 60` |
| 安全封存移除外掛 | `uv run "$env:USERPROFILE\.gemini\config\plugins\guabao\scripts\guabao_updater.py" --uninstall <name>` |

## 📝 外掛註冊表初始化與新增/移除維護 (Initialization & Maintenance)
如果使用者是第一次使用 GuaBao，或者系統中尚未存在 `plugins_inventory.yaml`，請執行以下操作：
1. **初始化**：若 GuaBao 尚未初始化，請複製 `plugins_inventory.template.yaml` 並重新命名為 `$GUABAO_HOME/plugins_inventory.yaml`。
2. **新增外掛與建立**：當使用者要求安裝或建立新的外掛時，Agent 必須：
   - 先呼叫 `check_naming_conflict` 確保名稱無衝突。
   - 若為安裝外部來源 (GitHub)，必須呼叫 `check_trusted_host` 比對 `trusted_hosts` 清單。若不在清單內，必須先警告使用者「此來源並非已知白名單」，等待使用者同意後再安裝。
   - 呼叫 `validate_install_path` 確認建立路徑位於 `$GUABAO_HOME/plugins/` 且命名合法。
   - 將外掛依類別登記至 `plugins_inventory.yaml` 中（若為第三方，記錄 `github_url` 與 `last_pulled_commit`）。
3. **移除/解除安裝外掛**：當使用者要求刪除外掛時，Agent **不應該**直接用指令刪除，而必須呼叫 `guabao_updater.py` 裡的 `uninstall_plugin(plugin_name, inventory_path)` 來執行封存與清理作業，並提醒使用者清除全域規則中的殘留。
4. **紀錄使用狀態 (可選)**：當 Agent 主動使用某個第三方或本地工具外掛時，建議呼叫 `mark_plugin_used(plugin_name, inventory_path)` 來更新其 `last_used_date`。GuaBao 會自動掃描超過 60 天未使用的閒置外掛並提醒使用者。

## 🚦 行為約束 (Behavioral Constraints)
根據 `plugins_inventory.yaml` 中的分類，你必須遵守以下相應的檔案存取與版本管理規則：

### 1. `git_tracked_skills` (類別一：自行開發的獨立開源專案)
這些外掛是使用者自行開發並推送到 GitHub 的獨立開源專案（如 `skill-guabao`、`bambu-print-craft`、`humanizing-ai-text`）。
- **模式**：`status: Repo = Runtime`。`plugins/<skill_name>/` 目錄本身就是獨立 Git Repo（含 `.git`）。
- **外層隔離鐵律**：所有 `Repo = Runtime` 外掛**必須**加入外層 `$GUABAO_HOME/.gitignore`（如 `plugins/<folder>/`），防止 `sync.ps1 push` 產生破損 nested gitlink。新增後務必跑 `--audit-drift` 確認通過。
- **可否編輯**：🟢 完全可以。
- **操作流程**：
  1. 直接在 `plugins/<skill_name>/` 編輯檔案，修改立即生效。
  2. 在該目錄直接執行 `git add`、`git commit`、`git push`。
  3. Push 完畢後執行 `--bump <skill_name>` 更新清單日期。
- **架構簡化**：全面廢除過往繁瑣的「Monorepo / Sync Required」模式。歷史留存外掛（如 `presentation_architect`）標記為 `Archived / Sunset`，不再需要 `sync_script` 拷貝。

### 2. `local_utility_skills` (類別二：Dotfiles 集中託管外掛)
這些是使用者本地使用、或直接由個人全域設定庫維護的實用工具包（如 `antigravity-image-master`、`global-wiki-query`、`agy-fast-gatekeeper`）。
- **模式**：`status: Dotfiles Tracked`。由全域 `antigravity-config` 倉庫統一進行多裝置版本控管與分發。
- **可否編輯**：🟢 完全可以。
- **操作流程**：
  1. 直接在 `config/plugins/<skill_name>/` 修改檔案，即刻生效。
  2. 修改後透過全域 `.\sync.ps1 push` 即可無縫同步至所有工作電腦，零跨目錄拷貝負擔。

### 3. `third_party_git_skills` (類別三：第三方 GitHub 專案)
這些是使用者手動從開源社群抓取下來的第三方外掛。不同生態系（Claude, Cursor, LangChain 等）的 Skill 架構不盡相同，GuaBao 的職責是在安裝/更新的當下，將其**正規化 (Normalize upon Import)** 成 Antigravity 環境標準格式，讓它們能獨立運作、無需依賴 GuaBao 的任何全局設定。

- **可否編輯**：🔴 嚴格禁止。除非使用者明確下達「強制客製化第三方套件」的指令。
- **安裝/更新規則**：依照以下標準流程操作：

  **Phase 1 — 取得與確認**
  1. **版本確認**：執行 `python <guabao_dir>/scripts/guabao_updater.py` 確認版本狀態（安裝時略過此步驟）。
  2. **安全封存舊版**：將現有的 `$GUABAO_HOME/plugins/<skill_name>/` 目錄移動至 `$GUABAO_HOME/archive/<skill_name>_YYYYMMDD/` 備份。
  3. **Clone 至暫存區**：從清單中的 `github_url` 執行 `git clone` 下載最新版本至**暫存目錄**（例如 `$GUABAO_HOME/tmp/<skill_name>/`）。

  **Phase 2 — 正規化 (Normalize upon Import)**
  4. **結構掃描**：在暫存目錄中，執行 `Get-ChildItem -Recurse -Filter SKILL.md` 找出 Skill 的實際存放位置（例如 `.claude/skills`、`config/skills` 或標準的 `skills/`）。
  5. **移動並清理（非複製）**：
     - 建立空的 `$GUABAO_HOME/plugins/<skill_name>/` 目錄。
     - 將掃描到的技能目錄**剪下**，搬移至 `$GUABAO_HOME/plugins/<skill_name>/skills/`。
     - 若暫存目錄中有 `rules/`、`hooks.json`、`mcp_config.json` 或 `README.md`，也一併搬移至目標目錄根目錄。
     - 完整刪除暫存目錄，確保不留下任何冗餘檔案。
  6. **中繼檔補完 (Auto-Polyfill)**：檢查 `$GUABAO_HOME/plugins/<skill_name>/plugin.json` 是否存在。若無，AI 必須根據專案名稱自動生成一份標準格式：
     ```json
     { "name": "<skill_name>" }
     ```

  **Phase 3 — 紀錄**
  7. **記錄路徑映射**：在 `plugins_inventory.yaml` 的 `source_skills_path` 欄位中，記錄**第 4 步掃描到的原始路徑**（例如 `.claude/skills`）。此欄位是未來 `guabao_updater.py` 執行跨路徑 Diff Scan 時的唯一依據。
  8. **同步版本紀錄**：取得 Clone 時的 Commit SHA，更新清單的 `last_pulled_date` 與 `last_pulled_commit`（可用 `--bump` 指令更新日期）。

- **⚠️ 重要原則**：正規化後，每個外掛應只在 `$GUABAO_HOME/plugins/<skill_name>/` 存放**一份**且符合 Antigravity 標準格式的檔案。即使移除 GuaBao，這些外掛依然必須能被 Antigravity 完美讀取。



### 4. `system_bundled_skills` (類別四：系統原生外掛)
伴隨 Antigravity 核心引擎更新的官方外掛，通常沒有單獨的版本號與外部連結。
- **可否編輯**：🔴 嚴格禁止。這些外掛屬於系統核心邊界，任何修改都可能導致不可預期的系統崩潰。
- **更新規則**：它們會隨著 Antigravity 軟體本體自動更新，Agent 不應介入。

### 5. 跨電腦同步聯動與防洩漏守則 (Cross-Device & Leakage Guard)
- **Dotfiles 同步聯動**：當使用 GuaBao 新增、更新或移除第三方外掛後，必須主動提醒使用者執行 `.\sync.ps1 push`，以確保改動能即時同步至家用與工作裝置。
- **防洩漏鐵律**：嚴禁在任何 `git_tracked_skills` 或 `plugins/` 內將含有個人筆記（`*draft*.md`）、環境金鑰（`*.env`、`mcp_config.json`）推送到公開 GitHub 倉庫。
