(() => {
  "use strict";

  const HOST_ID = "help-panel-host";
  const STYLE_ID = "workbench-guide-styles";
  const MESSAGES = {
    en: {
      title: "Basic CAD feature guide",
      startHeading: "Getting started: a simple block",
      startSave: "Before experimenting, use Save .cadworkbench.json to download a copy of the current document.",
      startBox: "In Create, choose Box. It creates the default box geometry; no dimensions dialog opens.",
      startEdit: "In the timeline, edit the Box entry's length, width, or height, then choose that entry's Replay to rebuild from history.",
      startEdge: "Select an edge on that same solid, then choose Fillet or Chamfer in Modify. If the result is too large, edit its radius or distance in the timeline and replay.",
      startSaveAgain: "Use Save .cadworkbench.json again to download the updated model.",
      sketchHeading: "Sketches, work planes, and constraints",
      sketchPlane: "Choose XY, XZ, or YZ (or another supported work plane) before New Sketch; the sketch uses the current plane.",
      sketchGeometry: "Sketch tools include Line (click two points), Circle (center, then rim), Closed Spline, and Project body edges.",
      sketchConstraints: "Select sketch geometry before applying Coincident, Horizontal, Vertical, Parallel, Tangent, Distance, or Radius constraints.",
      sketchClosed: "Sketch Extrude and Sketch Revolve need a closed loop or circle. Under-constrained points can be dragged; over-constrained sketches show a diagnosis.",
      featuresHeading: "Create, modify, and select geometry",
      featuresCreate: "Create includes Box, Extrude, Revolve, Sweep, Loft, Contour, Boolean, and Mirror.",
      featuresEdges: "To target a particular edge, pick it before using Fillet, Chamfer, or Axis from Edge.",
      featuresFaces: "Pick a face to target with Planar Cut or Press/Pull. Offset Work Plane can use the current plane or a picked face as its reference. Selection identifies a geometric face or edge, not a screen pointer.",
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
      startHeading: "開始使用：建立簡單方塊",
      startSave: "開始實驗前，先使用「儲存（Save）」下載目前文件的 .cadworkbench.json 副本。",
      startBox: "在「建立（Create）」中選擇「方塊（Box）」。它會建立預設方塊幾何，不會開啟尺寸對話框。",
      startEdit: "在時間軸編輯「方塊（Box）」項目的 length（長度）、width（寬度）或 height（高度），再按該項目的「重播（Replay）」從歷史記錄重建。",
      startEdge: "在同一個實體上選取一條邊，再於「修改（Modify）」中選擇「倒圓角（Fillet）」或「倒角（Chamfer）」。若結果過大，可在時間軸調整 radius（半徑）或 distance（距離），再重播。",
      startSaveAgain: "再次使用「儲存（Save）」下載更新後的 .cadworkbench.json。",
      sketchHeading: "草圖、工作平面與約束",
      sketchPlane: "新增草圖（New Sketch）前，先選擇 XY、XZ、YZ 或其他支援的工作平面；草圖使用目前平面。",
      sketchGeometry: "草圖工具包含線段（Line，點選兩點）、圓（Circle，先選圓心，再選取圓周）、封閉樣條（Closed Spline），以及投影實體邊線（Project body edges）。",
      sketchConstraints: "先選取草圖幾何，再套用重合（Coincident）、水平（Horizontal）、垂直（Vertical）、平行（Parallel）、相切（Tangent）、距離（Distance）或半徑（Radius）約束。",
      sketchClosed: "草圖擠出（Sketch Extrude）與草圖旋轉（Sketch Revolve）需要封閉輪廓或圓。欠約束的點可拖曳；過度約束時會顯示診斷訊息。",
      featuresHeading: "建立、修改與選取幾何",
      featuresCreate: "「建立（Create）」包含方塊（Box）、擠出（Extrude）、旋轉（Revolve）、掃掠（Sweep）、放樣（Loft）、輪廓擠出（Contour）、布林運算（Boolean）與鏡射（Mirror）。",
      featuresEdges: "若要指定目標邊，先選取該邊，再使用倒圓角（Fillet）、倒角（Chamfer）或由邊建立軸（Axis from Edge）。",
      featuresFaces: "選取一個面，即可指定平面切割（Planar Cut）或按壓／拉動（Press/Pull）的目標；偏移工作平面（Offset Work Plane）可使用目前平面，也可選取一個面作參考。選取的是幾何面或邊，不是螢幕座標指標。",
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
    { heading: "sketchHeading", items: ["sketchPlane", "sketchGeometry", "sketchConstraints", "sketchClosed"] },
    { heading: "featuresHeading", items: ["featuresCreate", "featuresEdges", "featuresFaces"] },
    { heading: "historyHeading", items: ["historyList", "historyReplay", "historyFailure"] },
    { heading: "materialsHeading", items: ["materialsUnits", "materialsExact", "materialsAssembly"] },
    { heading: "assemblyHeading", items: ["assemblyDemos", "assemblyCustom", "assemblyLimits"] },
    { heading: "filesHeading", items: ["filesOpen", "filesScope"] },
  ];

  let registeredWorkbenchUI = null;
  let host = null;
  let guideRoot = null;
  let textBindings = [];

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

  function makeGuide() {
    const bindings = [];
    const panel = document.createElement("section");
    panel.className = "workbench-guide";
    panel.setAttribute("aria-labelledby", "workbench-guide-title");

    const title = document.createElement("h2");
    title.id = "workbench-guide-title";
    bindText(title, "title", bindings);
    panel.appendChild(title);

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

    return { panel, bindings };
  }

  function injectStyles() {
    if (!document.head || document.getElementById(STYLE_ID)) return;
    const style = document.createElement("style");
    style.id = STYLE_ID;
    style.textContent = "#help-panel-host .workbench-guide{font-size:.92em;line-height:1.45}#help-panel-host .workbench-guide h2{margin:0 0 .6em}#help-panel-host .workbench-guide__section+.workbench-guide__section{margin-top:.5em}#help-panel-host .workbench-guide summary{cursor:pointer;font-weight:600}#help-panel-host .workbench-guide__items{margin:.45em 0 0;padding-inline-start:1.35em}#help-panel-host .workbench-guide__items li+li{margin-top:.35em}";
    document.head.appendChild(style);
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

    textBindings.forEach(({ key, fallbackKey, node }) => {
      let value;
      try {
        value = api.t(key);
      } catch (_error) {
        value = null;
      }
      if (typeof value !== "string" || value === key || value.length === 0) {
        value = MESSAGES[locale][fallbackKey] || MESSAGES.en[fallbackKey] || key;
      }
      node.nodeValue = value;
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
