(() => {
  "use strict";

  const HOST_ID = "help-panel-host";
  const STYLE_ID = "workbench-guide-styles";
  const MCP_SERVER_NAME = "3d-modeling-tool";
  const MCP_EXECUTABLE = "/Applications/3D Modeling Tool.app/Contents/Resources/Backend/ModelingBackend";
  const MCP_ADD_COMMAND = `claude mcp add --transport stdio --scope user ${MCP_SERVER_NAME} -- "${MCP_EXECUTABLE}" --mcp`;
  const MCP_CONFIG = JSON.stringify({
    mcpServers: {
      [MCP_SERVER_NAME]: {
        type: "stdio",
        command: MCP_EXECUTABLE,
        args: ["--mcp"],
      },
    },
  }, null, 2);
  const MCP_LIST_COMMAND = "claude mcp list";
  const MCP_CLIENT_STATUS_COMMAND = "/mcp";
  const MCP_GET_COMMAND = `claude mcp get ${MCP_SERVER_NAME}`;
  const MCP_REMOVE_COMMAND = `claude mcp remove --scope user ${MCP_SERVER_NAME}`;
  const MESSAGES = {
    en: {
      title: "Basic CAD feature guide",
      connectHeading: "Connect Claude Code",
      connectIntro: "For the installed macOS app: install and sign in to the Claude Code CLI separately, place 3D Modeling Tool.app in /Applications, and start the app before connecting. If it is installed elsewhere, adjust the executable path wherever it appears. This app has no CAD API key field.",
      connectReadOnly: "MCP provides read-only queries of the current model; it cannot edit CAD or documents.",
      connectSetupStep: "In a terminal, add this user-level server (available in all projects):",
      connectCopySetup: "Copy terminal setup command",
      connectJsonStep: "Optional project-scoped alternative in .mcp.json (only for this project, unlike the user-scoped command above).",
      connectJsonInstructions: "Merge this mcpServers entry into the project's .mcp.json. If that file already exists, keep its other server entries; do not replace the whole file.",
      connectJsonApproval: "Start Claude Code from that project and approve the server prompt. Use this OR the user-scoped terminal command above, not both.",
      connectCopyJson: "Copy JSON configuration",
      connectCheckStep: "Check the connection from the client:",
      connectCheckTerminal: "In a terminal:",
      connectCopyList: "Copy Claude Code status command",
      connectCheckClient: "Inside Claude Code:",
      connectCopyMcp: "Copy Claude Code /mcp command",
      connectVerify: "Confirm 3d-modeling-tool shows Connected. Then ask Claude to call get_model_summary and compare its model name with the current app document. This is a user-run client check; the app cannot confirm Claude Code login or connection.",
      connectTestLimit: "The packaged MCP has been tested with an SDK client; signed-in Claude Code end-to-end has not yet been verified.",
      connectSampleStep: "Try this mass-properties question:",
      connectSamplePrompt: "Use get_mass_properties for the current part and assembly. Report each part's and assembly's volume in mm³, mass in kg, and center of mass in mm. Label part versus assembly, and report unavailable exact measurements without estimating.",
      connectCopySample: "Copy sample question",
      connectToolsHeading: "Supported read-only tools",
      connectToolSummary: "Read the current document and model summary.",
      connectToolHistory: "Read a bounded page of feature history.",
      connectToolMass: "Read available exact mass, volume, and center of mass.",
      connectToolAssembly: "Read assembly members, joints, coordinates, and poses.",
      connectTroubleshootingHeading: "Troubleshooting",
      connectTroubleshooting: "Start the app first. After an app restart, reconnect the MCP server in Claude Code; the MCP wrapper reads the changing port from connection.json automatically, so do not enter a port or HTTP URL. If the server name already exists, inspect it before changing anything:",
      connectCopyGet: "Copy server inspection command",
      connectReplaceWarning: "Only if you decide to replace the user-scoped server, remove it and then run the setup command again:",
      connectCopyRemove: "Copy remove command",
      connectDataNote: "Model information you ask Claude to read is sent to your chosen AI provider.",
      copySuccess: "Copied to clipboard.",
      copyFailure: "Copy failed. Select and copy the text above manually.",
      startHeading: "Getting started: a simple block",
      startSave: "Before experimenting, use Save .cadworkbench.json to download a copy of the current document.",
      startBox: "In Create, choose Box. It creates the default box geometry; no dimensions dialog opens.",
      startEdit: "In the timeline, edit the Box entry's length, width, or height, then choose that entry's Replay to rebuild from history.",
      startEdge: "Select an edge on that same solid, then choose Fillet or Chamfer in Modify. If the result is too large, edit its radius or distance in the timeline and replay.",
      startSaveAgain: "Use Save .cadworkbench.json again to download the updated model.",
      sketchHeading: "Sketches, work planes, and constraints",
      sketchPlane: "Use the Construction Plane panel to create or select a named/world plane, then choose it for the next sketch.",
      constructionPlaneLimits: "Use Pick then click model edges or yellow vertices. Along Path keeps appending edges from one body in connected order; choose Sketch path for ordered sketch entity IDs. Distance/fraction use arc length, target uses the unique nearest projection. At corners the outgoing tangent wins. Sketch spline paths interpolate Catmull–Rom samples as BSplines. Path frame X projects world Z (world X fallback). Angle/Two Edges require straight edges. Clear picks for typed values; changed topology may require repicking.",
      sketchGeometry: "Sketch Create and Modify menus group lines and points, three rectangle modes, five circle modes, arcs, polygons, slots, ellipses, conics, control/fit/closed splines, text in a frame or on a path, mirror and sketch patterns, plus trim, extend, break, fillet, chamfer, offset, move/copy, scale, parameters and G2 blends. Project body edges is also available. Choose a tool, set its small parameter panel, then click points on the work plane (Circle: center, then rim). Entity tools accept IDs prefilled from selection; Escape returns to selection. Lengths are mm and angles are degrees.",
      sketchConstraints: "Select sketch geometry before applying Coincident, Horizontal, Vertical, Parallel, Tangent, Distance, or Radius constraints.",
      sketchClosed: "Sketch Extrude and Sketch Revolve need a closed loop, circle, ellipse, or line-and-arc loop such as a slot. Construction geometry is dashed and excluded from profiles; centerlines are dash-dot. Under-constrained points can be dragged; over-constrained sketches show a diagnosis. Tool failures preserve the sketch; undo/redo and saved documents preserve the new entities.",
      featuresHeading: "Create, modify, and select geometry",
      featuresCreate: "Create includes Box, Cylinder, Extrude, Revolve, Sweep, Loft, Contour, and Mirror.",
      featuresBodies: "The Solid bodies panel creates offset Box or Cylinder bodies. Click a body in the list to make it active for later modeling actions.",
      featuresCombine: "Combine uses one target and one or more tools for Join, Cut, or Intersect. Keep tools is off by default. Disconnected positive-volume results remain one composite body; fragments are not separately editable. Assembly components are not operands.",
      featuresBodyScope: "Mass properties and single-body exports refer only to the active body. Save the document to retain all bodies.",
      featuresEdges: "To target a particular edge, pick it before using Fillet, Chamfer, or Axis from Edge.",
      featuresFaces: "Pick faces or edges only from the active body. Construction face references capture that body. Tangent and point-based Perpendicular support smooth curved faces; Use picked point fills the projected surface point. Offset and legacy perpendicular placement require planar faces.",
      historyHeading: "Timeline replay and recovery",
      historyList: "The left list is replayable modeling history, not a Fusion-style feature tree. Editable values appear beside their history entry.",
      historyReplay: "Use an entry's Replay after changing its values, or Replay at the top of the timeline to rebuild the history.",
      historyFailure: "If an operation or replay fails, the last-good body is retained and the status area reports the error. Correct the selection or value, then replay.",
      materialsHeading: "Units, materials, and physical properties",
      materialsUnits: "Geometry is in millimeters (mm); material density is entered in kilograms per cubic meter (kg/m³).",
      materialsExact: "Mass and centroid are shown only when exact native OCCT geometry supports the calculation. Otherwise the readout is unavailable, not an estimate.",
      materialsAssembly: "Assembly volume and mass are additive across parts without overlap subtraction. Assembly COM mass-weights each part centroid after its current rigid-pose transform.",
      assemblyHeading: "Custom assemblies and joint demos",
      assemblyDemos: "The toolbar's Revolute, Slider, and other joint demo buttons load sample assemblies; they are not custom components.",
      assemblyCustom: "For a custom assembly, use Capture current part to ground the first component. Capture each additional part after choosing its existing parent and joint type in the Assembly panel, then select and drive a joint.",
      assemblyLimits: "Assembly drive is open-chain kinematics only. It does not simulate contact, collision response, gravity, or FEA.",
      filesHeading: "Save, Open, and supported scope",
      filesOpen: "Save downloads a .cadworkbench.json document. Open selects a document in the browser and validates and replays it before replacing the current document; the server does not open filesystem paths.",
      filesScope: "This is a work-in-progress workbench, not a full Fusion or Onshape equivalent. It has no feature tree, contact/collision simulation, gravity dynamics, FEA, surface or mesh modeling, CAM, or drawings.",
    },
    "zh-TW": {
      title: "基本 CAD 特徵指南",
      connectHeading: "連接 Claude Code",
      connectIntro: "此設定適用於已安裝的 macOS App。請另外安裝並登入 Claude Code CLI，將 3D Modeling Tool.app 放在 /Applications，並先啟動 App 再連線。若安裝在其他位置，請在實際採用的設定中替換可執行檔路徑。本 App 沒有 CAD API 金鑰欄位。",
      connectReadOnly: "MCP 僅能讀取目前模型，不能編輯 CAD 模型或文件。",
      connectSetupStep: "在終端機執行以下指令，將伺服器加入使用者範圍（所有專案皆可使用）：",
      connectCopySetup: "複製終端機設定指令",
      connectJsonStep: "可選方式：在專案的 .mcp.json 設定（僅適用此專案，與上方使用者範圍指令不同）。",
      connectJsonInstructions: "將此 mcpServers 項目合併到專案的 .mcp.json。若檔案已存在，請保留其他伺服器項目，不要覆寫整個檔案。",
      connectJsonApproval: "請從該專案啟動 Claude Code，並在提示時核准此伺服器。請選用此方式或上方使用者範圍終端機指令，不要兩種都設定。",
      connectCopyJson: "複製 JSON 設定",
      connectCheckStep: "從用戶端檢查連線：",
      connectCheckTerminal: "在終端機執行：",
      connectCopyList: "複製 Claude Code 狀態指令",
      connectCheckClient: "在 Claude Code 中執行：",
      connectCopyMcp: "複製 Claude Code /mcp 指令",
      connectVerify: "確認 3d-modeling-tool 顯示 Connected。接著請 Claude 呼叫 get_model_summary，並將回傳的模型名稱與 App 中目前文件名稱比對。這是由使用者在用戶端檢查；App 無法確認 Claude Code 是否已登入或連線。",
      connectTestLimit: "已使用 SDK 用戶端測試套件內的 MCP；尚未以已登入的 Claude Code 完整驗證端到端連線。",
      connectSampleStep: "試著詢問質量性質：",
      connectSamplePrompt: "請使用 get_mass_properties 查詢目前零件及組合件。分別列出各零件與組合件的體積（mm³）、質量（kg）及質心（mm），清楚標示零件或組合件；若無法取得精確測量值，請註明無法提供，不要估算。",
      connectCopySample: "複製範例問題",
      connectToolsHeading: "支援的唯讀工具",
      connectToolSummary: "讀取目前文件與模型摘要。",
      connectToolHistory: "分頁讀取有限範圍的特徵歷史。",
      connectToolMass: "讀取可取得的精確質量、體積及質心。",
      connectToolAssembly: "讀取組合件元件、關節、座標及姿態。",
      connectTroubleshootingHeading: "疑難排解",
      connectTroubleshooting: "請先啟動 App。App 重新啟動後，請在 Claude Code 重新連線 MCP 伺服器；MCP 包裝程式會自動從 connection.json 讀取每次啟動時變動的連接埠，因此不必輸入連接埠或 HTTP URL。若伺服器名稱已存在，請先檢查，不要自動移除或覆寫：",
      connectCopyGet: "複製伺服器檢查指令",
      connectReplaceWarning: "只有在你決定要取代使用者範圍的伺服器時，才執行移除，再重新執行上方設定指令：",
      connectCopyRemove: "複製移除指令",
      connectDataNote: "你要求 Claude 讀取的模型資訊會傳送給你選擇的 AI 服務提供者。",
      copySuccess: "已複製到剪貼簿。",
      copyFailure: "複製失敗。請選取上方文字並手動複製。",
      startHeading: "開始使用：建立簡單方塊",
      startSave: "開始實驗前，先使用「儲存（Save）」下載目前文件的 .cadworkbench.json 副本。",
      startBox: "在「建立（Create）」中選擇「方塊（Box）」。它會建立預設方塊幾何，不會開啟尺寸對話框。",
      startEdit: "在時間軸編輯「方塊（Box）」項目的 length（長度）、width（寬度）或 height（高度），再按該項目的「重播（Replay）」從歷史記錄重建。",
      startEdge: "在同一個實體上選取一條邊，再於「修改（Modify）」中選擇「倒圓角（Fillet）」或「倒角（Chamfer）」。若結果過大，可在時間軸調整 radius（半徑）或 distance（距離），再重播。",
      startSaveAgain: "再次使用「儲存（Save）」下載更新後的 .cadworkbench.json。",
      sketchHeading: "草圖、工作平面與約束",
      sketchPlane: "使用「建構基準面」面板建立或選取命名／世界基準面，再將它設為下一個草圖使用。",
      constructionPlaneLimits: "按「選取」後點選模型邊或黃色頂點。沿路徑會依連接順序累加同一實體的邊；草圖路徑使用依序排列的圖元 ID。距離／比例使用弧長，目標取唯一最近投影。轉角採離開線段的切向。草圖樣條由 Catmull–Rom 取樣點插值為 BSpline。框架 X 為世界 Z 的投影（必要時改用世界 X）。角度／兩邊線仍需直線邊；清除選取可用輸入值，拓撲改變可能需重選。",
      sketchGeometry: "草圖建立與修改選單包含線段與點、三種矩形、五種圓、弧、多邊形、槽、橢圓、圓錐曲線、控制點／擬合點／封閉樣條、框內／路徑文字、鏡射與草圖陣列，以及修剪、延伸、打斷、圓角、倒角、偏移、移動／複製、縮放、參數與 G2 混接曲線。也可投影實體邊線。選擇工具並設定參數面板，再在工作平面點選位置（圓：先選圓心，再選取圓周）。圖元工具可輸入 ID，並從選取預填；Esc 返回選取模式。長度為 mm，角度為度。",
      sketchConstraints: "先選取草圖幾何，再套用重合（Coincident）、水平（Horizontal）、垂直（Vertical）、平行（Parallel）、相切（Tangent）、距離（Distance）或半徑（Radius）約束。",
      sketchClosed: "草圖擠出（Sketch Extrude）與草圖旋轉（Sketch Revolve）需要封閉輪廓、圓、橢圓或由線與弧組成的封閉槽。建構幾何以虛線顯示且不計入輪廓；中心線以點畫線顯示。欠約束的點可拖曳；過度約束時會顯示診斷訊息。工具失敗不會變更草圖；復原／重做與儲存文件都保留新圖元。",
      featuresHeading: "建立、修改與選取幾何",
      featuresCreate: "「建立（Create）」包含方塊（Box）、圓柱體（Cylinder）、擠出（Extrude）、旋轉（Revolve）、掃掠（Sweep）、放樣（Loft）、輪廓擠出（Contour）與鏡射（Mirror）。",
      featuresBodies: "「實體列表」可建立偏移的方塊或圓柱實體。點選列表中的實體即可設為後續建模操作的作用中實體。",
      featuresCombine: "「組合」以一個目標及一或多個工具執行合併、切割或相交；「保留工具」預設關閉。不相連但體積為正的結果仍是一個複合實體，片段無法分別編輯。組立元件不會作為操作物件。",
      featuresBodyScope: "質量屬性與單一實體匯出僅指作用中實體。請儲存文件以保留所有實體。",
      featuresEdges: "若要指定目標邊，先選取該邊，再使用倒圓角（Fillet）、倒角（Chamfer）或由邊建立軸（Axis from Edge）。",
      featuresFaces: "只能選取作用中實體的面或邊。建構面參考會固定該實體。切線與點定位垂直支援光滑曲面；「使用選取點」填入投影後的曲面點。偏移與舊版垂直定位仍要求平面面。",
      historyHeading: "時間軸重播與錯誤復原",
      historyList: "左側清單是可重播的建模歷史，不是 Fusion 式特徵樹。可編輯的數值會顯示在歷史項目旁。",
      historyReplay: "修改數值後，按該項目的重播（Replay）；也可按時間軸頂端的重播（Replay）重建整段歷史。",
      historyFailure: "操作或重播（Replay）失敗時會保留最後一次有效的實體，並在狀態列顯示錯誤。修正選取或數值後再重播。",
      materialsHeading: "單位、材料與物理性質",
      materialsUnits: "幾何單位為毫米（mm）；材料密度以公斤／立方公尺（kg/m³）輸入。",
      materialsExact: "只有精確的原生 OCCT 幾何可支援質量與形心計算時才會顯示結果；否則會標示無法取得，不會提供估算值。",
      materialsAssembly: "組合件的體積與質量是各元件直接相加，不扣除重疊部分；組合件質心（COM）則將各元件質心轉換至目前剛體姿態後，按質量加權計算。",
      assemblyHeading: "自訂組合件與關節示範",
      assemblyDemos: "工具列中的轉動關節（Revolute）、滑動關節（Slider）等關節示範按鈕會載入範例組合件，並非自訂元件。",
      assemblyCustom: "建立自訂組合件時，先使用擷取目前零件（Capture current part）將第一個元件設為固定根件。新增其他元件時，先在組合件（Assembly）面板選擇既有父元件與關節類型，再擷取元件，然後選取並驅動（Drive）關節。",
      assemblyLimits: "組合件驅動（Drive）僅支援開鏈運動學；不模擬接觸、碰撞回應、重力或 FEA。",
      filesHeading: "儲存、開啟與支援範圍",
      filesOpen: "儲存（Save）會下載 .cadworkbench.json 文件；開啟（Open）可在瀏覽器中選取文件，並在取代目前文件前驗證及重播其歷史。伺服器不會開啟檔案系統路徑。",
      filesScope: "這是持續開發中的工作台，並非完整的 Fusion 或 Onshape 替代品。它不具備特徵樹、接觸／碰撞模擬、重力動力學、FEA、曲面或網格建模、CAM 或工程圖功能。",
    },
  };

  const SECTIONS = [
    { heading: "startHeading", ordered: true, items: ["startSave", "startBox", "startEdit", "startEdge", "startSaveAgain"] },
    { heading: "sketchHeading", items: ["sketchPlane", "constructionPlaneLimits", "sketchGeometry", "sketchConstraints", "sketchClosed"] },
    { heading: "featuresHeading", items: ["featuresCreate", "featuresBodies", "featuresCombine", "featuresBodyScope", "featuresEdges", "featuresFaces"] },
    { heading: "historyHeading", items: ["historyList", "historyReplay", "historyFailure"] },
    { heading: "materialsHeading", items: ["materialsUnits", "materialsExact", "materialsAssembly"] },
    { heading: "assemblyHeading", items: ["assemblyDemos", "assemblyCustom", "assemblyLimits"] },
    { heading: "filesHeading", items: ["filesOpen", "filesScope"] },
  ];

  let registeredWorkbenchUI = null;
  let host = null;
  let guideRoot = null;
  let textBindings = [];
  let copyStatusBindings = [];
  let activeLocale = "en";

  function validWorkbenchUI(api) {
    return api && typeof api.getLocale === "function" && typeof api.t === "function" &&
      typeof api.registerMessages === "function" && typeof api.applyTranslations === "function";
  }

  function registerMessages(api) {
    if (registeredWorkbenchUI === api) return true;
    try {
      api.registerMessages("guide", MESSAGES);
      registeredWorkbenchUI = api;
      return true;
    } catch (_error) {
      return false;
    }
  }

  function bindText(parent, key, bindings) {
    const node = document.createTextNode("");
    parent.appendChild(node);
    bindings.push({ key: `guide.${key}`, fallbackKey: key, node });
  }

  function addTextElement(parent, tagName, key, bindings, className) {
    const element = document.createElement(tagName);
    if (className) element.className = className;
    bindText(element, key, bindings);
    parent.appendChild(element);
    return element;
  }

  function appendCodeBlock(parent, value, buttonKey, bindings, statuses, localizedKey) {
    const block = document.createElement("div");
    block.className = "workbench-guide__copy-block";

    const pre = document.createElement("pre");
    pre.className = "workbench-guide__code";
    pre.setAttribute("tabindex", "0");
    const code = document.createElement("code");
    if (localizedKey) bindText(code, localizedKey, bindings);
    else code.appendChild(document.createTextNode(value));
    pre.appendChild(code);
    block.appendChild(pre);

    const button = document.createElement("button");
    button.setAttribute("type", "button");
    button.className = "workbench-guide__copy-button";
    bindText(button, buttonKey, bindings);

    const status = document.createElement("span");
    status.className = "workbench-guide__copy-status";
    status.setAttribute("role", "status");
    status.setAttribute("aria-live", "polite");
    status.id = `workbench-guide-copy-status-${statuses.length + 1}`;
    button.setAttribute("aria-describedby", status.id);
    const statusText = document.createTextNode("");
    status.appendChild(statusText);
    const statusBinding = { node: statusText, key: null };
    statuses.push(statusBinding);

    button.addEventListener("click", () => copyText(code.textContent, statusBinding));
    block.appendChild(button);
    block.appendChild(status);
    parent.appendChild(block);
    return block;
  }

  function appendTool(parent, name, descriptionKey, bindings) {
    const item = document.createElement("li");
    const toolName = document.createElement("code");
    toolName.appendChild(document.createTextNode(name));
    item.appendChild(toolName);
    item.appendChild(document.createTextNode(" — "));
    bindText(item, descriptionKey, bindings);
    parent.appendChild(item);
  }

  function makeConnectionSection(bindings, statuses) {
    const details = document.createElement("details");
    details.className = "workbench-guide__section workbench-guide__section--connect";
    details.open = true;

    const summary = document.createElement("summary");
    bindText(summary, "connectHeading", bindings);
    details.appendChild(summary);

    const content = document.createElement("div");
    content.className = "workbench-guide__connect-content";
    addTextElement(content, "p", "connectIntro", bindings);
    addTextElement(content, "p", "connectReadOnly", bindings, "workbench-guide__read-only-note");

    const steps = document.createElement("ol");
    steps.className = "workbench-guide__items workbench-guide__connect-steps";

    const setup = document.createElement("li");
    addTextElement(setup, "p", "connectSetupStep", bindings);
    appendCodeBlock(setup, MCP_ADD_COMMAND, "connectCopySetup", bindings, statuses);
    const json = document.createElement("details");
    json.className = "workbench-guide__optional-config";
    const jsonSummary = document.createElement("summary");
    bindText(jsonSummary, "connectJsonStep", bindings);
    json.appendChild(jsonSummary);
    addTextElement(json, "p", "connectJsonInstructions", bindings);
    appendCodeBlock(json, MCP_CONFIG, "connectCopyJson", bindings, statuses);
    addTextElement(json, "p", "connectJsonApproval", bindings);
    setup.appendChild(json);
    steps.appendChild(setup);

    const check = document.createElement("li");
    addTextElement(check, "p", "connectCheckStep", bindings);
    addTextElement(check, "p", "connectCheckTerminal", bindings);
    appendCodeBlock(check, MCP_LIST_COMMAND, "connectCopyList", bindings, statuses);
    addTextElement(check, "p", "connectCheckClient", bindings);
    appendCodeBlock(check, MCP_CLIENT_STATUS_COMMAND, "connectCopyMcp", bindings, statuses);
    addTextElement(check, "p", "connectVerify", bindings);
    addTextElement(check, "p", "connectTestLimit", bindings, "workbench-guide__data-note");
    steps.appendChild(check);

    const sample = document.createElement("li");
    addTextElement(sample, "p", "connectSampleStep", bindings);
    appendCodeBlock(sample, "", "connectCopySample", bindings, statuses, "connectSamplePrompt");
    steps.appendChild(sample);

    content.appendChild(steps);
    addTextElement(content, "h3", "connectToolsHeading", bindings);
    const tools = document.createElement("ul");
    tools.className = "workbench-guide__items";
    appendTool(tools, "get_model_summary", "connectToolSummary", bindings);
    appendTool(tools, "get_history_page", "connectToolHistory", bindings);
    appendTool(tools, "get_mass_properties", "connectToolMass", bindings);
    appendTool(tools, "get_assembly_state", "connectToolAssembly", bindings);
    content.appendChild(tools);

    addTextElement(content, "h3", "connectTroubleshootingHeading", bindings);
    addTextElement(content, "p", "connectTroubleshooting", bindings);
    appendCodeBlock(content, MCP_GET_COMMAND, "connectCopyGet", bindings, statuses);
    addTextElement(content, "p", "connectReplaceWarning", bindings);
    appendCodeBlock(content, MCP_REMOVE_COMMAND, "connectCopyRemove", bindings, statuses);
    addTextElement(content, "p", "connectDataNote", bindings, "workbench-guide__data-note");
    details.appendChild(content);
    return details;
  }

  function makeGuide() {
    const bindings = [];
    const statuses = [];
    const panel = document.createElement("section");
    panel.className = "workbench-guide";
    panel.setAttribute("aria-labelledby", "workbench-guide-title");

    const title = document.createElement("h2");
    title.id = "workbench-guide-title";
    bindText(title, "title", bindings);
    panel.appendChild(title);

    panel.appendChild(makeConnectionSection(bindings, statuses));

    SECTIONS.forEach((section) => {
      const details = document.createElement("details");
      details.className = "workbench-guide__section";
      const summary = document.createElement("summary");
      bindText(summary, section.heading, bindings);
      details.appendChild(summary);

      const list = document.createElement(section.ordered ? "ol" : "ul");
      list.className = "workbench-guide__items";
      section.items.forEach((key) => {
        const item = document.createElement("li");
        bindText(item, key, bindings);
        list.appendChild(item);
      });
      details.appendChild(list);
      panel.appendChild(details);
    });

    return { panel, bindings, statuses };
  }

  function injectStyles() {
    if (!document.head || document.getElementById(STYLE_ID)) return;
    const style = document.createElement("style");
    style.id = STYLE_ID;
    style.textContent = "#help-panel-host .workbench-guide{font-size:.92em;line-height:1.45}#help-panel-host .workbench-guide h2{margin:0 0 .6em}#help-panel-host .workbench-guide__section+.workbench-guide__section{margin-top:.5em}#help-panel-host .workbench-guide summary{cursor:pointer;font-weight:600}#help-panel-host .workbench-guide__section--connect{padding:.35em .45em;border:1px solid var(--line);border-radius:4px}#help-panel-host .workbench-guide__section--connect>summary{font-size:1.04em;color:var(--text)}#help-panel-host .workbench-guide__optional-config{margin:.45em 0 0}#help-panel-host .workbench-guide__optional-config>summary{font-weight:500}#help-panel-host .workbench-guide__connect-content>p{margin:.45em 0}#help-panel-host .workbench-guide__connect-steps>li+li{margin-top:.7em}#help-panel-host .workbench-guide__read-only-note{font-weight:600}#help-panel-host .workbench-guide__copy-block{display:flex;flex-wrap:wrap;align-items:flex-start;gap:.35em;margin:.35em 0}#help-panel-host .workbench-guide__code{flex:1 1 18rem;min-width:0;max-width:100%;margin:0;padding:.45em;overflow-wrap:anywhere;white-space:pre-wrap;user-select:text;background:var(--panel);border:1px solid var(--line);border-radius:3px}#help-panel-host .workbench-guide__code code{font:inherit;overflow-wrap:anywhere;white-space:pre-wrap}#help-panel-host .workbench-guide__copy-button{flex:0 0 auto}#help-panel-host .workbench-guide__copy-status{flex:1 1 100%;min-height:1em}#help-panel-host .workbench-guide__data-note{color:var(--muted)}#help-panel-host .workbench-guide__items{margin:.45em 0 0;padding-inline-start:1.35em}#help-panel-host .workbench-guide__items li+li{margin-top:.35em}";
    style.textContent += "#help-panel-host .workbench-guide__copy-button{flex:0 1 auto;min-width:0;max-width:100%;white-space:normal;overflow-wrap:anywhere}";
    document.head.appendChild(style);
  }

  function translatedText(api, key, locale) {
    let value;
    try {
      value = api.t(`guide.${key}`);
    } catch (_error) {
      value = null;
    }
    if (typeof value !== "string" || value === `guide.${key}` || value.length === 0) {
      value = MESSAGES[locale][key] || MESSAGES.en[key] || key;
    }
    return value;
  }

  function setCopyStatus(binding, key) {
    binding.key = key;
    binding.node.nodeValue = translatedText(window.WorkbenchUI, key, activeLocale);
  }

  function copyText(value, statusBinding) {
    try {
      const clipboard = window.navigator && window.navigator.clipboard;
      if (!clipboard || typeof clipboard.writeText !== "function") {
        setCopyStatus(statusBinding, "copyFailure");
        return;
      }
      const result = clipboard.writeText(value);
      Promise.resolve(result).then(
        () => setCopyStatus(statusBinding, "copySuccess"),
        () => setCopyStatus(statusBinding, "copyFailure"),
      );
    } catch (_error) {
      setCopyStatus(statusBinding, "copyFailure");
    }
  }

  function updateText(api, localeHint) {
    let locale = localeHint;
    try {
      const currentLocale = api.getLocale();
      if (currentLocale === "en" || currentLocale === "zh-TW") locale = currentLocale;
    } catch (_error) {
      // Use the event locale or English fallback if the host service is unavailable.
    }
    if (locale !== "en" && locale !== "zh-TW") locale = "en";
    activeLocale = locale;

    textBindings.forEach(({ key, fallbackKey, node }) => {
      node.nodeValue = translatedText(api, fallbackKey, locale);
    });
    copyStatusBindings.forEach(({ key, node }) => {
      if (key) node.nodeValue = translatedText(api, key, locale);
    });

    try {
      api.applyTranslations(guideRoot);
    } catch (_error) {
      // The guide text is already translated in place; an optional host pass may fail safely.
    }
  }

  function mount(localeHint) {
    if (typeof document === "undefined" || typeof window === "undefined") return false;
    const target = document.getElementById(HOST_ID);
    const api = window.WorkbenchUI;
    if (!target || !validWorkbenchUI(api) || !registerMessages(api)) return false;

    if (host !== target || !guideRoot) {
      injectStyles();
      const guide = makeGuide();
      host = target;
      guideRoot = guide.panel;
      textBindings = guide.bindings;
      copyStatusBindings = guide.statuses;
      target.appendChild(guideRoot);
    }

    updateText(api, localeHint);
    return true;
  }

  function onLanguageChange(event) {
    const locale = event && event.detail && event.detail.locale;
    mount(locale);
  }

  function mountWhenReady() {
    if (typeof document === "undefined") return;
    if (document.readyState === "loading") {
      document.addEventListener("DOMContentLoaded", () => mount());
    } else {
      mount();
    }
  }

  if (typeof window !== "undefined") {
    window.WorkbenchGuide = Object.freeze({ mount: () => mount() });
    window.addEventListener("workbench:languagechange", onLanguageChange);
  }
  mountWhenReady();
})();
