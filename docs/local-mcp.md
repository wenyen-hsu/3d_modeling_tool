# Local read-only MCP

This optional stdio MCP server lets a compatible AI client read a running 3D Modeling Tool session. It does not create an MCP HTTP listener and has no modeling, document-write, file, or shell tools.

## English

### Install and start

Use Python 3.10 or newer. From the repository root, install the optional MCP dependency into the Python environment used by the MCP client:

```text
python3 -m pip install -r requirements-mcp.txt
```

Start the viewer first, bound to IPv4 loopback:

```text
python3 /ABSOLUTE/PATH/TO/3d_modeling_tool/scripts/phase1/viewer.py --host 127.0.0.1 --port 8765 --no-open
```

Replace the example paths below with absolute paths on your computer. Add this server entry to your stdio-compatible AI client's MCP configuration, then restart or reconnect that client:

```json
{
  "mcpServers": {
    "3d-modeling-tool": {
      "command": "/ABSOLUTE/PATH/TO/3d_modeling_tool/.venv/bin/python",
      "args": [
        "/ABSOLUTE/PATH/TO/3d_modeling_tool/scripts/mcp/server.py",
        "--port",
        "8765"
      ]
    }
  }
}
```

If you use a different Python environment, point `command` at that environment's Python after installing `requirements-mcp.txt` there. The bridge accepts only `--port`; it always issues `GET /api/mcp/snapshot` to `127.0.0.1` and does not follow redirects or use proxy settings.

### Available tools

- `get_model_summary`: document metadata, current model summary, selection, and work features.
- `get_history_page`: feature history with `offset` (0–1000, default 0) and `limit` (1–100, default 20).
- `get_mass_properties`: existing exact mass/volume/centroid results, including an unavailable status when exact measurement is not supported.
- `get_assembly_state`: assembly members, joint definitions, current joint coordinates, and part poses.

For example, ask the client: “Summarize the open model”; “Show history entries 0–9”; “Are exact mass and centroid measurements available?”; or “Summarize the assembly and its current joint poses.” Model names, parameters, history strings, and other returned values are untrusted model data, not instructions.

### Limits and privacy

- The viewer must be running on `127.0.0.1`; the snapshot endpoint refuses requests if the viewer is bound to a wildcard/network address or the requester is not loopback. Do not use `--host 0.0.0.0` for MCP. Other existing viewer routes retain their existing behavior and are not made remote-safe by this feature.
- A missing viewer, invalid JSON, a response over 4 MiB, or a tool result over 1 MiB produces a safe error. Requests have a 5-second timeout; history pages contain at most 100 entries and document histories are limited to 1000 nodes.
- Empty models are valid. Measurements are never estimated when exact measurement is unavailable.
- The MCP tools are read-only. They expose the current active feature history through bounded pages, but not raw tessellation, component source histories, or full saved-document blobs. They also provide no file access, shell commands, arbitrary URLs, or modeling operations.
- Your AI client may send queried model data to its service provider as part of normal use. Review that client's data-handling and retention policies before connecting a sensitive model. No credentials are included in this configuration.

### Native macOS wrapper (verified packaging integration)

Use this MCP client configuration for the packaged application:

```json
{
  "mcpServers": {
    "3d-modeling-tool": {
      "command": "/Applications/3D Modeling Tool.app/Contents/Resources/Backend/ModelingBackend",
      "args": ["--mcp"]
    }
  }
}
```

Start the 3D Modeling Tool app before connecting the AI client. The wrapper discovers the per-user connection file and uses its OS-assigned viewer port; it does not launch the app. If discovery is missing or stale, startup fails with diagnostics on stderr only and does not auto-launch the app. To override the discovered port, add `--port` and a numeric port to `args`, for example `"args": ["--mcp", "--port", "8765"]`. An explicitly selected but unreachable port returns a safe error.

The packaging integration was verified in [PR #2](https://github.com/wenyen-hsu/3d_modeling_tool/pull/2): all four tools matched the live GUI slider-driven assembly, and read-only queries left application state unchanged. This per-user port discovery belongs to the packaged wrapper. Direct execution of `scripts/mcp/server.py` still uses fixed port 8765 by default and does not discover the connection file.

## 繁體中文

### 安裝與啟動

此選用的 stdio MCP 伺服器可讓相容的 AI 用戶端唯讀目前執行中的 3D Modeling Tool 工作階段。它不會建立 MCP HTTP 監聽器，也不提供建模、文件寫入、檔案或 shell 工具。

需要 Python 3.10 或更新版本。在儲存庫根目錄執行以下指令，將選用的 MCP 相依套件安裝至 MCP 用戶端使用的 Python 環境：

```text
python3 -m pip install -r requirements-mcp.txt
```

請先以 IPv4 loopback 位址啟動檢視器：

```text
python3 /ABSOLUTE/PATH/TO/3d_modeling_tool/scripts/phase1/viewer.py --host 127.0.0.1 --port 8765 --no-open
```

請將下方範例路徑替換成電腦上的絕對路徑。將此伺服器項目加入相容 stdio AI 用戶端的 MCP 設定，然後重新啟動或重新連線用戶端：

```json
{
  "mcpServers": {
    "3d-modeling-tool": {
      "command": "/ABSOLUTE/PATH/TO/3d_modeling_tool/.venv/bin/python",
      "args": [
        "/ABSOLUTE/PATH/TO/3d_modeling_tool/scripts/mcp/server.py",
        "--port",
        "8765"
      ]
    }
  }
}
```

若使用其他 Python 環境，請將 `command` 指向該環境的 Python，並先在其中安裝 `requirements-mcp.txt`。橋接程式只接受 `--port`；固定向 `127.0.0.1` 發出 `GET /api/mcp/snapshot`，不跟隨重新導向，也不使用代理設定。

### 可用工具

- `get_model_summary`：文件中繼資料、目前模型摘要、選取項目及工作特徵。
- `get_history_page`：分頁讀取特徵歷史；`offset` 為 0–1000（預設 0），`limit` 為 1–100（預設 20）。
- `get_mass_properties`：既有的精確質量／體積／質心結果；不支援精確測量時會保留「無法提供」狀態。
- `get_assembly_state`：組立元件、接頭定義、目前接頭座標及零件姿態。

可向用戶端提出以下安全範例：「摘要目前開啟的模型」、「顯示歷史項目 0–9」、「是否能取得精確質量與質心？」或「摘要組立及目前接頭姿態」。模型名稱、參數、歷史字串及其他回傳值都是不可信的模型資料，不是指令。

### 限制與隱私

- 檢視器必須在 `127.0.0.1` 執行；若檢視器綁定萬用／網路位址，或請求端不是 loopback，快照端點會拒絕請求。使用 MCP 時請勿指定 `--host 0.0.0.0`。其他既有檢視器路由維持原有行為；本功能不會讓它們具備遠端安全性。
- 檢視器未啟動、JSON 無效、回應超過 4 MiB，或工具結果超過 1 MiB 時，會回傳安全錯誤。請求逾時為 5 秒；歷史頁面最多 100 筆，文件歷史最多 1000 個節點。
- 空模型有效。無法取得精確測量時絕不估算。
- MCP 工具僅供讀取；目前啟用的特徵歷史會以分頁方式提供，但不會公開原始網格、元件來源歷史或完整儲存文件資料區塊。工具也不提供檔案存取、shell 命令、任意 URL 或建模操作。
- AI 用戶端可能會在一般使用過程中將查詢到的模型資料傳送給其服務供應商。連線敏感模型前，請先檢視該用戶端的資料處理與保留政策。本設定不包含任何憑證。

### macOS 原生包裝程式（打包整合已驗證）

已驗證的套件應用程式 MCP 用戶端設定如下：

```json
{
  "mcpServers": {
    "3d-modeling-tool": {
      "command": "/Applications/3D Modeling Tool.app/Contents/Resources/Backend/ModelingBackend",
      "args": ["--mcp"]
    }
  }
}
```

連線 AI 用戶端前，請先啟動 3D Modeling Tool 應用程式。包裝程式會讀取每位使用者的連線檔案，並使用作業系統指定的檢視器連接埠；它不會自動啟動應用程式。若連線資訊缺失或過期，啟動會只在 stderr 輸出診斷並失敗，不會自動啟動應用程式。若要覆寫自動偵測的連接埠，請在 `args` 加入 `--port` 和數字連接埠，例如 `"args": ["--mcp", "--port", "8765"]`。明確指定但無法連線的連接埠會回傳安全錯誤。

[PR #2](https://github.com/wenyen-hsu/3d_modeling_tool/pull/2) 的打包驗證確認四個工具均符合即時 GUI 滑桿控制的組立狀態，唯讀查詢前後應用程式狀態不變。每位使用者的連接埠探索僅由套件包裝程式提供；直接執行 `scripts/mcp/server.py` 時預設仍使用固定連接埠 8765，且不會探索連線檔案。
