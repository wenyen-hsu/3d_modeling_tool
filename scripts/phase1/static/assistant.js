(function (window, document) {
  "use strict";

  const MAX_QUESTION_CHARS = 4000;
  const MAX_RESPONSE_BYTES = 256 * 1024;
  const DEFAULT_TIMEOUT_MS = 30000;
  const registeredUis = new WeakSet();
  const mountedHosts = new WeakMap();
  let stylesInstalled = false;

  const MESSAGES = {
    en: {
      title: "Modeling assistant",
      intro: "Ask about benign CAD parts and assemblies. Advice is not engineering verification.",
      questionLabel: "Question",
      questionPlaceholder: "Describe the part or modeling question (up to 4,000 characters).",
      offlineButton: "Get offline advice",
      askButton: "Ask my AI",
      settingsSummary: "AI endpoint settings",
      endpointLabel: "OpenAI-compatible /chat/completions endpoint",
      endpointPlaceholder: "http://localhost:1234/v1/chat/completions",
      modelLabel: "Model name",
      modelPlaceholder: "Enter the model name for this endpoint",
      tokenLabel: "Optional API token",
      tokenPlaceholder: "Held only in this page's memory",
      consentLabel: "I consent to send only this question and the fixed assistant prompt to the endpoint above.",
      privacyNote: "No CAD model, history, selection, files, environment data, or conversation is read or sent. The configured token, if any, is sent only in the Authorization header. The endpoint must allow browser CORS.",
      clearSettings: "Clear settings",
      cancelRequest: "Cancel request",
      badgeReady: "No answer yet",
      badgeSending: "AI request in progress",
      badgeOffline: "Offline reference (not AI)",
      badgeAi: "AI response received (unverified advice)",
      badgeFailure: "AI request failed (no fallback)",
      statusReady: "Choose offline advice or explicitly ask your configured AI endpoint.",
      statusOffline: "Offline reference shown. No AI request was made.",
      statusSending: "Sending only the current question to the configured endpoint…",
      statusAi: "AI response received. This is unverified advice; verify engineering decisions independently.",
      statusCancelled: "Request cancelled. No offline fallback was run.",
      statusChanged: "Inputs changed; the previous result was cleared and any request was cancelled.",
      statusSettingsCleared: "Settings cleared. No request was made.",
      errorQuestionRequired: "Enter a question before asking your AI endpoint.",
      errorQuestionTooLong: "Questions must be 4,000 characters or fewer.",
      errorEndpointRequired: "Enter an endpoint in settings.",
      errorEndpointInvalid: "Endpoint must be an HTTPS /chat/completions URL, or HTTP on localhost, 127.0.0.1, or [::1]. Credentials, query strings, and fragments are not allowed.",
      errorModelRequired: "Enter a model name in settings.",
      errorConsentRequired: "Check the consent box before sending this question.",
      errorTokenInvalid: "The optional token is invalid. Use a single-line token of at most 4,096 characters.",
      errorRequestFailed: "The AI request failed. No offline advice was generated. Choose Get offline advice to request local guidance.",
      errorTimeout: "The AI request timed out. No offline advice was generated. Choose Get offline advice to request local guidance.",
      errorResponseInvalid: "The endpoint returned an unreadable response. No offline advice was generated.",
      errorResponseTooLarge: "The endpoint response exceeded the allowed size. No offline advice was generated.",
      offlineLimits: "Not available in this workbench: FEA, contact or collision response, physics dynamics, gravity simulation, CAM, and drawings.",
      offlineBracket: "Bracket / plate workflow: use the supported sketch and extrude operations to form the main plate. Add each required hole with a separate, individually placed Hole operation; rectangular and circular Patterns fuse translated or rotated copies of the entire current solid, not hole-feature patterns. Use the Solid bodies panel to create offset Box or Cylinder bodies, then Combine a selected target with one or more tool bodies using Join, Cut, or Intersect. Keep tools is optional. Check clearances and dimensions yourself.",
      offlineShaft: "Shaft / axisymmetric workflow: use the existing Revolve operation for a profile-driven body; the Cylinder body control is also available for simple cylindrical geometry. Add later details such as holes with separate, individually placed supported operations. Verify dimensions, fits, and strength with appropriate engineering checks outside this workbench.",
      offlineHoles: "Holes / repeated locations: use a separate, individually placed supported Hole operation for each hole. Rectangular and circular Patterns fuse translated or rotated copies of the entire current solid; they do not pattern individual hole cuts, so do not use them to create a repeated-hole layout. The workbench does not provide thread specification or interference analysis.",
      offlineAssembly: "Open-chain assembly workflow: capture a component as the grounded root, add each child under an existing parent, then choose a supported rigid, revolute, slider, cylindrical, pin-slot, planar, or ball joint. Drive joints to inspect kinematic poses. Closed loops are refused.",
      offlineGeneral: "Start by defining units (the workbench uses mm), the overall envelope, interfaces, and the features that must remain editable. Create an offset Box or Cylinder as a separate body, or start with a supported sketch plus extrude or Revolve. The Solid bodies panel lets you activate a body and Combine a target with one or more tools using Join, Cut, or Intersect; Keep tools is off by default. Disconnected positive-volume results remain one composite body, not separately editable fragments. Assembly components are not Combine operands. Mass properties and single-body exports use the active body; save the document to retain all bodies. Recommendations are conceptual and not a claim of Fusion parity.",
    },
    "zh-TW": {
      title: "建模助理",
      intro: "可詢問一般 CAD 零件與組立；建議不等於工程驗證。",
      questionLabel: "問題",
      questionPlaceholder: "描述零件或建模問題（最多 4,000 個字元）。",
      offlineButton: "取得離線建議",
      askButton: "詢問我的 AI",
      settingsSummary: "AI 端點設定",
      endpointLabel: "相容 OpenAI 的 /chat/completions 端點",
      endpointPlaceholder: "http://localhost:1234/v1/chat/completions",
      modelLabel: "模型名稱",
      modelPlaceholder: "輸入此端點使用的模型名稱",
      tokenLabel: "選填 API 權杖",
      tokenPlaceholder: "只保留在此頁面的記憶體中",
      consentLabel: "我同意只將此問題與固定的助理提示詞傳送至上方端點。",
      privacyNote: "不會讀取或傳送 CAD 模型、歷史、選取項目、檔案、環境資料或對話。若設定權杖，只會放在 Authorization 標頭。端點必須允許瀏覽器 CORS。",
      clearSettings: "清除設定",
      cancelRequest: "取消請求",
      badgeReady: "尚無回答",
      badgeSending: "AI 請求進行中",
      badgeOffline: "離線參考（非 AI）",
      badgeAi: "已收到 AI 回覆（未驗證建議）",
      badgeFailure: "AI 請求失敗（未改用離線回答）",
      statusReady: "選擇離線建議，或明確詢問已設定的 AI 端點。",
      statusOffline: "已顯示離線參考；未發出 AI 請求。",
      statusSending: "正在將目前問題傳送至設定的端點…",
      statusAi: "已收到 AI 回覆。這是未驗證建議；請自行進行工程驗證。",
      statusCancelled: "請求已取消；未執行離線替代回答。",
      statusChanged: "輸入已變更；先前結果已清除，進行中的請求已取消。",
      statusSettingsCleared: "設定已清除；未發出請求。",
      errorQuestionRequired: "請先輸入問題，再詢問 AI 端點。",
      errorQuestionTooLong: "問題不得超過 4,000 個字元。",
      errorEndpointRequired: "請在設定中輸入端點。",
      errorEndpointInvalid: "端點必須是 HTTPS /chat/completions 網址，或 localhost、127.0.0.1、[::1] 上的 HTTP。不得含帳密、查詢字串或片段。",
      errorModelRequired: "請在設定中輸入模型名稱。",
      errorConsentRequired: "傳送問題前，請先勾選同意選項。",
      errorTokenInvalid: "選填權杖無效；請使用不含換行且不超過 4,096 個字元的權杖。",
      errorRequestFailed: "AI 請求失敗。未產生離線建議；若要取得本機指引，請另按「取得離線建議」。",
      errorTimeout: "AI 請求逾時。未產生離線建議；若要取得本機指引，請另按「取得離線建議」。",
      errorResponseInvalid: "端點回傳的內容無法讀取。未產生離線建議。",
      errorResponseTooLarge: "端點回應超過允許大小。未產生離線建議。",
      offlineLimits: "本工作台不提供 FEA、接觸或碰撞回應、物理動力學、重力模擬、CAM 或工程圖。",
      offlineBracket: "支架／板件流程：使用支援的草圖與擠出操作建立主板。每個孔位分別使用一個支援且個別定位的「孔」操作；矩形與圓形陣列會平移或旋轉並融合整個目前實體的複本，不是孔特徵陣列。可在「實體列表」建立偏移的方塊或圓柱實體，再以「組合」選取目標及一或多個工具實體，執行合併、切割或相交；可選擇保留工具。請自行檢查間隙與尺寸。",
      offlineShaft: "軸／軸對稱零件流程：剖面驅動本體可使用現有支援的「旋轉」操作；簡單圓柱幾何也可使用「圓柱體」建立實體。後續細節（例如孔）請使用各自獨立且個別定位的支援操作。尺寸、公差配合與強度仍須在工作台外使用適當工程方法驗證。",
      offlineHoles: "孔與重複孔位：每個孔位分別使用一個支援且個別定位的「孔」操作。矩形與圓形陣列會平移或旋轉並融合整個目前實體的複本，不會陣列個別孔切削，因此不要用來建立重複孔位。本工作台不提供螺紋規格或干涉分析。",
      offlineAssembly: "開鏈組立流程：先擷取元件作為固定根元件，再將每個子元件掛在既有父元件下，並選擇支援的固定、旋轉、滑動、圓柱、銷槽、平面或球形關節。可驅動關節檢視運動學姿態。系統會拒絕閉合迴路。",
      offlineGeneral: "先定義單位（本工作台使用 mm）、外形包絡、介面與需要保留可編輯性的特徵。可在「實體列表」建立偏移的獨立方塊或圓柱實體，也可從支援的草圖、擠出或旋轉開始。「組合」可將一個目標與一或多個工具實體執行合併、切割或相交；「保留工具」預設關閉。不相連但體積為正的結果仍是一個複合實體，不會拆成可分別編輯的片段。組立元件不會作為組合工具。質量屬性與單一實體匯出使用作用中實體；儲存文件可保留所有實體。此建議不代表與 Fusion 等同。",
    },
  };

  const OFFLINE_KEYWORDS = [
    {
      topic: "assembly",
      terms: [
        /\bassembly\b/i, /\bjoint\b/i, /\blinkage\b/i, /\blink\b/i,
        /\bopen[ -]?chain\b/i, /\bkinematic/i, /組立/, /組裝/, /關節/, /連桿/, /運動學/,
      ],
    },
    {
      topic: "holes",
      terms: [
        /\bhole\b/i, /\bholes\b/i, /\bdrill/i, /\bpattern\b/i, /\bbolt/i,
        /孔/, /螺栓/, /螺絲/, /陣列/, /孔位/,
      ],
    },
    {
      topic: "shaft",
      terms: [
        /\bshaft\b/i, /\baxisymmetric\b/i, /\brevolv(e|ed|ing)\b/i,
        /\bspindle\b/i, /軸對稱/, /旋轉/, /轉軸/, /軸心/,
      ],
    },
    {
      topic: "bracket",
      terms: [
        /\bbracket\b/i, /\bplate\b/i, /\bmount(ing)?\b/i, /支架/, /托架/, /板件/, /底板/, /固定板/,
      ],
    },
  ];

  const SYSTEM_PROMPT = [
    "You are an advisory assistant for benign mechanical CAD parts and assemblies only.",
    "Give conceptual, conservative modeling-method recommendations and answer questions; do not claim to inspect a model or verify engineering results.",
    "You have no access to CAD state, selections, documents, files, application history, environment, credentials, tools, or shell.",
    "Never execute code, shell commands, tools, or CAD operations; never edit or generate changes to a model. Do not request or infer secrets.",
    "The workbench supports Box and Cylinder body creation and a body list for active-body selection. Combine operates on one selected target and one or more selected tool bodies with Join, Cut, or Intersect; Keep tools is off by default. Disconnected positive-volume results remain one composite body, and assembly components are not operands. Mass properties and single-body exports apply to the active body. Do not claim Fusion parity or native macOS verification. Also supported: sketches with lines, midpoint lines, points, rectangles, circles, arcs, polygons, slots, ellipses, conics, control/fit/closed splines, text in frames or on paths, and projected body edges; sketch mirror and rectangular/circular entity patterns, construction and centerlines, trim/extend/break, fillet/chamfer, offset, move/copy, scale, parameter editing, and G2 blend curves. Sketch menus use work-plane point picking and entity IDs with mm lengths and degree angles. Sketch patterns copy selected sketch entities, unlike solid Patterns. Also supported: extrude, Revolve, sweep, loft, mirror, fillet, chamfer, shell, planar cut, translate, and Press/Pull; work planes, axes, and points; and open-chain rigid, revolute, slider, cylindrical, pin-slot, planar, and ball joints with kinematic drives. A Hole operation cuts one hole at a time, so repeated holes need separate individually placed operations. Rectangular and circular solid Patterns translate or rotate and fuse copies of the entire current solid; they are not feature patterns and do not pattern hole cuts.",
    "Closed assembly loops are refused. FEA, contact/collision response, gravity and physics dynamics, CAM, and drawings are not available; do not claim they are supported.",
    "Keep advice unverified and remind the user to perform appropriate independent engineering checks. Reply in English or Traditional Chinese matching the question.",
  ].join(" ");

  class ResponseTooLargeError extends Error {}

  function classifyOfflineQuestion(question) {
    const text = String(question || "");
    for (const entry of OFFLINE_KEYWORDS) {
      if (entry.terms.some((term) => term.test(text))) return entry.topic;
    }
    return "general";
  }

  function validateEndpoint(value) {
    const raw = String(value || "").trim();
    if (!raw) return { ok: false, reason: "required" };
    if (/[?#]/.test(raw)) return { ok: false, reason: "invalid" };

    let endpoint;
    try {
      endpoint = new URL(raw);
    } catch (_error) {
      return { ok: false, reason: "invalid" };
    }

    const host = endpoint.hostname.toLowerCase();
    const loopback = host === "localhost" || host === "127.0.0.1" || host === "[::1]" || host === "::1";
    const secure = endpoint.protocol === "https:" || (endpoint.protocol === "http:" && loopback);
    const authority = raw.match(/^[a-z][a-z\d+.-]*:\/\/([^/?#]*)/i);
    if (
      !secure || endpoint.username || endpoint.password || (authority && authority[1].includes("@")) ||
      !endpoint.pathname.endsWith("/chat/completions")
    ) {
      return { ok: false, reason: "invalid" };
    }

    return { ok: true, url: endpoint.href };
  }

  function installStyles() {
    if (stylesInstalled) return;
    const style = document.createElement("style");
    style.textContent = `
      .workbench-assistant { color: inherit; font: inherit; line-height: 1.45; }
      .workbench-assistant *, .workbench-assistant *::before, .workbench-assistant *::after { box-sizing: border-box; }
      .workbench-assistant .wa-title { margin: 0 0 4px; font-size: 1.1em; }
      .workbench-assistant .wa-intro, .workbench-assistant .wa-privacy, .workbench-assistant .wa-status { margin: 4px 0 8px; color: var(--muted, #9aa3ad); }
      .workbench-assistant .wa-field { display: grid; gap: 4px; margin: 8px 0; }
      .workbench-assistant textarea, .workbench-assistant input:not([type="checkbox"]) { width: 100%; min-width: 0; padding: 6px; color: var(--text, #e6e8eb); background: var(--bg, #2f3338); border: 1px solid var(--hair, #3d424a); border-radius: 3px; font: inherit; }
      .workbench-assistant textarea { min-height: 92px; resize: vertical; }
      .workbench-assistant button { margin: 4px 4px 4px 0; padding: 5px 8px; color: var(--text, #e6e8eb); background: var(--btn, #353a41); border: 1px solid var(--hair, #3d424a); border-radius: 3px; font: inherit; cursor: pointer; }
      .workbench-assistant button:disabled { opacity: .5; cursor: wait; }
      .workbench-assistant details { margin: 8px 0; padding: 7px; border: 1px solid var(--hair, #3d424a); border-radius: 3px; }
      .workbench-assistant summary { cursor: pointer; font-weight: 600; }
      .workbench-assistant .wa-consent { display: flex; align-items: flex-start; gap: 7px; margin: 8px 0; }
      .workbench-assistant .wa-consent input { margin-top: 3px; }
      .workbench-assistant .wa-badge { display: inline-block; margin: 8px 0 0; padding: 3px 7px; border: 1px solid var(--hair, #3d424a); border-radius: 10px; font-size: .92em; }
      .workbench-assistant .wa-answer { min-height: 44px; margin: 6px 0; white-space: pre-wrap; overflow-wrap: anywhere; }
    `;
    document.head.appendChild(style);
    stylesInstalled = true;
  }

  function makeElement(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function attachControl(node, name) {
    node.setAttribute("data-assistant-control", name);
    return node;
  }

  function makeField(labelKey, control, labelNode) {
    const label = makeElement("label", "wa-field");
    const caption = makeElement("span");
    label.appendChild(caption);
    label.appendChild(control);
    labelNode[labelKey] = caption;
    return label;
  }

  function normalizeLocale(locale) {
    return locale === "zh-TW" ? "zh-TW" : "en";
  }

  function getTranslation(ui, locale, key, params) {
    const fullKey = `assistant.${key}`;
    const translated = ui.t(fullKey, params);
    if (typeof translated === "string" && translated !== fullKey) return translated;
    return MESSAGES[locale][key] || MESSAGES.en[key] || fullKey;
  }

  function registerMessages(ui) {
    if (registeredUis.has(ui)) return;
    ui.registerMessages("assistant", MESSAGES);
    registeredUis.add(ui);
  }

  function mount(host, options) {
    const target = host || document.getElementById("assistant-panel-host");
    const ui = window.WorkbenchUI;
    if (
      !target || !ui || typeof ui.getLocale !== "function" ||
      typeof ui.registerMessages !== "function" || typeof ui.t !== "function"
    ) return null;
    if (mountedHosts.has(target)) return mountedHosts.get(target);

    registerMessages(ui);
    installStyles();

    const timeoutMs = options && Number.isFinite(options.timeoutMs) && options.timeoutMs > 0
      ? options.timeoutMs
      : DEFAULT_TIMEOUT_MS;
    const state = {
      locale: normalizeLocale(ui.getLocale()),
      answer: { kind: "none" },
      statusKey: "statusReady",
      activeRequest: null,
      requestSequence: 0,
      busy: false,
    };

    const root = makeElement("section", "workbench-assistant");
    root.setAttribute("data-workbench-assistant", "");
    root.setAttribute("role", "region");

    const title = makeElement("h2", "wa-title");
    const intro = makeElement("p", "wa-intro");
    const textLabels = {};
    const question = attachControl(makeElement("textarea"), "question");
    question.maxLength = MAX_QUESTION_CHARS;
    question.spellcheck = true;
    const questionLabel = makeField("question", question, textLabels);

    const offlineButton = attachControl(makeElement("button"), "offline-button");
    offlineButton.type = "button";
    const askButton = attachControl(makeElement("button"), "ask-button");
    askButton.type = "button";
    const cancelButton = attachControl(makeElement("button"), "cancel-button");
    cancelButton.type = "button";
    cancelButton.hidden = true;

    const settings = makeElement("details", "wa-settings");
    const settingsSummary = makeElement("summary");
    const endpoint = attachControl(makeElement("input"), "endpoint");
    endpoint.type = "url";
    endpoint.autocomplete = "url";
    const endpointLabel = makeField("endpoint", endpoint, textLabels);
    const model = attachControl(makeElement("input"), "model");
    model.type = "text";
    model.autocomplete = "off";
    const modelLabel = makeField("model", model, textLabels);
    const token = attachControl(makeElement("input"), "token");
    token.type = "password";
    token.autocomplete = "off";
    token.spellcheck = false;
    token.maxLength = 4096;
    const tokenLabel = makeField("token", token, textLabels);
    const consentLabel = makeElement("label", "wa-consent");
    const consent = attachControl(makeElement("input"), "consent");
    consent.type = "checkbox";
    const consentText = makeElement("span");
    consentLabel.appendChild(consent);
    consentLabel.appendChild(consentText);
    const privacy = makeElement("p", "wa-privacy");
    const clearButton = attachControl(makeElement("button"), "clear-settings");
    clearButton.type = "button";
    settings.appendChild(settingsSummary);
    settings.appendChild(endpointLabel);
    settings.appendChild(modelLabel);
    settings.appendChild(tokenLabel);
    settings.appendChild(consentLabel);
    settings.appendChild(privacy);
    settings.appendChild(clearButton);

    const badge = attachControl(makeElement("div", "wa-badge"), "provenance");
    badge.setAttribute("role", "status");
    const answer = attachControl(makeElement("div", "wa-answer"), "answer");
    answer.setAttribute("aria-live", "polite");
    const status = attachControl(makeElement("p", "wa-status"), "status");
    status.setAttribute("aria-live", "polite");

    root.appendChild(title);
    root.appendChild(intro);
    root.appendChild(questionLabel);
    root.appendChild(offlineButton);
    root.appendChild(askButton);
    root.appendChild(cancelButton);
    root.appendChild(settings);
    root.appendChild(badge);
    root.appendChild(answer);
    root.appendChild(status);
    target.appendChild(root);

    function tr(key, params) {
      return getTranslation(ui, state.locale, key, params);
    }

    function answerText() {
      if (state.answer.kind === "offline") {
        const advice = tr(`offline${state.answer.topic[0].toUpperCase()}${state.answer.topic.slice(1)}`);
        return `${advice}\n\n${tr("offlineLimits")}`;
      }
      if (state.answer.kind === "ai") return state.answer.text;
      if (state.answer.kind === "error") return tr(state.answer.key);
      return "";
    }

    function badgeKey() {
      if (state.activeRequest) return "badgeSending";
      if (state.answer.kind === "offline") return "badgeOffline";
      if (state.answer.kind === "ai") return "badgeAi";
      if (state.answer.kind === "error") return "badgeFailure";
      return "badgeReady";
    }

    function renderLocalized() {
      root.setAttribute("lang", state.locale);
      root.setAttribute("aria-label", tr("title"));
      title.textContent = tr("title");
      intro.textContent = tr("intro");
      textLabels.question.textContent = tr("questionLabel");
      question.placeholder = tr("questionPlaceholder");
      offlineButton.textContent = tr("offlineButton");
      askButton.textContent = tr("askButton");
      settingsSummary.textContent = tr("settingsSummary");
      textLabels.endpoint.textContent = tr("endpointLabel");
      endpoint.placeholder = tr("endpointPlaceholder");
      textLabels.model.textContent = tr("modelLabel");
      model.placeholder = tr("modelPlaceholder");
      textLabels.token.textContent = tr("tokenLabel");
      token.placeholder = tr("tokenPlaceholder");
      consentText.textContent = tr("consentLabel");
      privacy.textContent = tr("privacyNote");
      clearButton.textContent = tr("clearSettings");
      cancelButton.textContent = tr("cancelRequest");
      badge.textContent = tr(badgeKey());
      answer.textContent = answerText();
      status.textContent = tr(state.statusKey);
      cancelButton.hidden = !state.activeRequest;
      offlineButton.disabled = state.busy;
      askButton.disabled = state.busy;
      if (typeof ui.applyTranslations === "function") ui.applyTranslations(root);
    }

    function clearAnswer() {
      state.answer = { kind: "none" };
    }

    function clearActiveRequest() {
      const active = state.activeRequest;
      if (!active) return false;
      state.activeRequest = null;
      state.requestSequence += 1;
      if (active.timer !== null) window.clearTimeout(active.timer);
      active.controller.abort();
      state.busy = false;
      return true;
    }

    function invalidateForInput(resetConsent) {
      if (resetConsent) consent.checked = false;
      const hadRequest = clearActiveRequest();
      const hadAnswer = state.answer.kind !== "none";
      if (hadRequest || hadAnswer) {
        clearAnswer();
        state.statusKey = "statusChanged";
        renderLocalized();
      }
    }

    function showError(key) {
      state.answer = { kind: "error", key };
      state.statusKey = key;
      renderLocalized();
    }

    function showOfflineAdvice() {
      const value = String(question.value || "");
      if (value.length > MAX_QUESTION_CHARS) {
        showError("errorQuestionTooLong");
        return;
      }
      clearActiveRequest();
      state.answer = { kind: "offline", topic: classifyOfflineQuestion(value) };
      state.statusKey = "statusOffline";
      state.busy = false;
      renderLocalized();
    }

    function validateInputs() {
      const questionValue = String(question.value || "");
      if (!questionValue.trim()) return { ok: false, key: "errorQuestionRequired" };
      if (questionValue.length > MAX_QUESTION_CHARS) return { ok: false, key: "errorQuestionTooLong" };
      const endpointResult = validateEndpoint(endpoint.value);
      if (!endpointResult.ok) {
        return { ok: false, key: endpointResult.reason === "required" ? "errorEndpointRequired" : "errorEndpointInvalid" };
      }
      const modelValue = String(model.value || "").trim();
      if (!modelValue) return { ok: false, key: "errorModelRequired" };
      if (!consent.checked) return { ok: false, key: "errorConsentRequired" };
      const tokenValue = String(token.value || "");
      if (tokenValue.length > 4096 || /[\r\n]/.test(tokenValue)) {
        return { ok: false, key: "errorTokenInvalid" };
      }
      return {
        ok: true,
        endpoint: endpointResult.url,
        model: modelValue,
        question: questionValue.trim(),
        token: tokenValue,
      };
    }

    async function readLimitedResponse(response) {
      const lengthHeader = response.headers && response.headers.get("content-length");
      const declaredLength = Number(lengthHeader);
      if (Number.isFinite(declaredLength) && declaredLength > MAX_RESPONSE_BYTES) {
        throw new ResponseTooLargeError();
      }
      if (!response.body || typeof response.body.getReader !== "function") {
        const text = await response.text();
        if (new TextEncoder().encode(text).byteLength > MAX_RESPONSE_BYTES) throw new ResponseTooLargeError();
        return text;
      }

      const reader = response.body.getReader();
      const chunks = [];
      let total = 0;
      try {
        while (true) {
          const item = await reader.read();
          if (item.done) break;
          const chunk = item.value instanceof Uint8Array ? item.value : new Uint8Array(item.value);
          total += chunk.byteLength;
          if (total > MAX_RESPONSE_BYTES) {
            try { await reader.cancel(); } catch (_error) {}
            throw new ResponseTooLargeError();
          }
          chunks.push(chunk);
        }
      } finally {
        try { reader.releaseLock(); } catch (_error) {}
      }
      const bytes = new Uint8Array(total);
      let offset = 0;
      for (const chunk of chunks) {
        bytes.set(chunk, offset);
        offset += chunk.byteLength;
      }
      return new TextDecoder("utf-8").decode(bytes);
    }

    function finishRequest(active) {
      if (active.timer !== null) {
        window.clearTimeout(active.timer);
        active.timer = null;
      }
      if (state.activeRequest !== active) return;
      if (!active.responseConsumed) active.controller.abort();
      state.activeRequest = null;
      state.busy = false;
    }

    async function askAi() {
      if (state.busy) return;
      const validation = validateInputs();
      if (!validation.ok) {
        showError(validation.key);
        return;
      }

      const controller = new window.AbortController();
      const active = {
        controller,
        id: ++state.requestSequence,
        timer: null,
        timedOut: false,
        responseConsumed: false,
      };
      state.activeRequest = active;
      state.busy = true;
      clearAnswer();
      state.statusKey = "statusSending";
      renderLocalized();

      active.timer = window.setTimeout(() => {
        active.timedOut = true;
        controller.abort();
      }, timeoutMs);

      const headers = { "Content-Type": "application/json" };
      if (validation.token) headers.Authorization = `Bearer ${validation.token}`;
      const payload = {
        model: validation.model,
        messages: [
          { role: "system", content: SYSTEM_PROMPT },
          { role: "user", content: validation.question },
        ],
      };

      try {
        const response = await window.fetch(validation.endpoint, {
          method: "POST",
          headers,
          body: JSON.stringify(payload),
          credentials: "omit",
          redirect: "error",
          referrerPolicy: "no-referrer",
          signal: controller.signal,
        });
        if (active.id !== state.requestSequence) return;
        if (!response.ok) throw new Error("request failed");
        const responseText = await readLimitedResponse(response);
        active.responseConsumed = true;
        if (active.id !== state.requestSequence) return;
        let data;
        try {
          data = JSON.parse(responseText);
        } catch (_error) {
          state.answer = { kind: "error", key: "errorResponseInvalid" };
          state.statusKey = "errorResponseInvalid";
          return;
        }
        const content = data && data.choices && data.choices[0] &&
          data.choices[0].message && data.choices[0].message.content;
        if (typeof content !== "string" || !content.trim()) {
          state.answer = { kind: "error", key: "errorResponseInvalid" };
          state.statusKey = "errorResponseInvalid";
          return;
        }
        state.answer = { kind: "ai", text: content };
        state.statusKey = "statusAi";
      } catch (error) {
        if (active.id !== state.requestSequence) return;
        const key = error instanceof ResponseTooLargeError
          ? "errorResponseTooLarge"
          : active.timedOut ? "errorTimeout" : "errorRequestFailed";
        state.answer = { kind: "error", key };
        state.statusKey = key;
      } finally {
        if (active.id === state.requestSequence) {
          finishRequest(active);
          renderLocalized();
        }
      }
    }

    question.addEventListener("input", () => invalidateForInput(true));
    endpoint.addEventListener("input", () => invalidateForInput(true));
    endpoint.addEventListener("change", () => invalidateForInput(true));
    model.addEventListener("input", () => invalidateForInput(true));
    model.addEventListener("change", () => invalidateForInput(true));
    token.addEventListener("input", () => invalidateForInput(true));
    token.addEventListener("change", () => invalidateForInput(true));
    consent.addEventListener("change", () => invalidateForInput(false));
    offlineButton.addEventListener("click", showOfflineAdvice);
    askButton.addEventListener("click", askAi);
    cancelButton.addEventListener("click", () => {
      if (clearActiveRequest()) {
        clearAnswer();
        state.statusKey = "statusCancelled";
        renderLocalized();
      }
    });
    clearButton.addEventListener("click", () => {
      clearActiveRequest();
      endpoint.value = "";
      model.value = "";
      token.value = "";
      consent.checked = false;
      clearAnswer();
      state.statusKey = "statusSettingsCleared";
      renderLocalized();
    });

    const onLanguageChange = (event) => {
      const eventLocale = event && event.detail && event.detail.locale;
      state.locale = normalizeLocale(eventLocale || ui.getLocale());
      renderLocalized();
    };
    window.addEventListener("workbench:languagechange", onLanguageChange);

    const instance = Object.freeze({
      host: target,
      root,
      destroy() {
        clearActiveRequest();
        window.removeEventListener("workbench:languagechange", onLanguageChange);
        if (root.parentNode) root.parentNode.removeChild(root);
        mountedHosts.delete(target);
      },
    });
    mountedHosts.set(target, instance);
    renderLocalized();
    return instance;
  }

  window.WorkbenchAssistant = Object.freeze({
    mount,
    classifyOfflineQuestion,
    validateEndpoint,
  });

  function autoMount() {
    const host = document.getElementById("assistant-panel-host");
    if (host && window.WorkbenchUI) mount(host);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", autoMount, { once: true });
  } else {
    autoMount();
  }
})(window, document);
