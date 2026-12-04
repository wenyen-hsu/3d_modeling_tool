# Fusion Design 工作區組成對照（僅公開 Autodesk API／Help）

> **Historical owner comparison (2026-11-24), not current product scope or acceptance.** The repository-parity and exclusion notes below are the owner's dated v3 comparison. They do not establish that SURFACE, MESH, or sheet-metal capabilities are currently excluded. See [`usage.md`](../usage.md) for current documented capabilities and the named current candidate checks for acceptance status.

**版本：** 1.4  
**日期：** 2026-11-24（Asia/Taipei）  
**依據（公開文件，非 REA、非 Fusion binary）：**

- [User-Interface Customization](https://help.autodesk.com/cloudhelp/ENU/Fusion-360-API/files/UserInterface_UM.htm) — Workspace → Toolbar Tabs → Toolbar Panels → Controls／CommandDefinitions  
- [Workspace Object](https://help.autodesk.com/cloudhelp/ENU/Fusion-360-API/files/Workspace.htm) — `toolbarTabs`／`toolbarPanels`；Design 工作區 ID `FusionSolidEnvironment`  
- [Features Object](https://help.autodesk.com/cloudhelp/ENU/Fusion-360-API/files/fusion_Features.htm) — `component.features.*`  
- [Sketches Object](https://help.autodesk.com/cloudhelp/ENU/Fusion-360-API/files/fusion_Sketches.htm) — `component.sketches`  
- [ChamferFeatures](https://help.autodesk.com/cloudhelp/ENU/Fusion-360-API/files/fusion_ChamferFeatures.htm)／[ExtrudeFeatures](https://help.autodesk.com/cloudhelp/ENU/Fusion-360-API/files/fusion_ExtrudeFeatures.htm)  
- [Joint reference](https://help.autodesk.com/cloudhelp/ENU/Fusion-Assemble/files/GUID-448D0BF0-6CD8-4E2F-AF94-58BAB7F716EC.htm)／[Joint types](https://help.autodesk.com/cloudhelp/ENU/Fusion-Assemble/files/GUID-8818AE31-958A-4A59-989B-9875A174C67A.htm)

**核與產品邊界：** 固體只經 `scripts/phase0/safe.py`。本文件不談 CAM／工程圖／模擬／渲染／電子。

---

## 1. 組成鏈（公開 API 物件模型）

```text
Application
 └─ UserInterface
     └─ Workspaces.itemById("FusionSolidEnvironment")   # Design
         ├─ toolbarTabs          # SOLID / SURFACE / MESH / SHEET METAL / TOOLS
         │   └─ toolbarPanels    # Create / Modify / Assemble / Construct …
         │       └─ controls → CommandDefinition → 指令
         └─ （文件模型）Design → rootComponent
             ├─ sketches         # Sketch 物件（平面上的曲線／約束／輪廓）
             ├─ features.*       # Extrude／Fillet／Chamfer／Shell／… Feature 物件
             ├─ constructionPlanes / Axes / Points
             └─ joints（Assemble）# Rigid…Ball 七種
```

公開 API 把「使用者在工具列按到的指令」與「時間軸上的特徵／草圖物件」分開：前者是 UI（Workspace→Tab→Panel→Command），後者是 `Sketches`／`Features` 集合裡的持久物件。

---

## 2. Design 工作區 → SOLID／SURFACE／MESH 分頁

依 [User-Interface Customization](https://help.autodesk.com/cloudhelp/ENU/Fusion-360-API/files/UserInterface_UM.htm)：Design 工作區的 toolbar tabs 含 **SOLID、SURFACE、MESH、SHEET METAL、TOOLS**。每個分頁對應一類資料與工作流；選 SOLID 時看到實體建模指令，選 MESH 時只露出網格相關指令。

| 分頁 | Fusion 公開意義 | 本倉庫對標 |
|---|---|---|
| **SOLID** | 實體建立／修改（擠出、倒圓、倒角、布林、抽殼…） | 主路徑：`safe.py` + 歷史／草圖／關節 |
| **SURFACE** | 曲面補面／修剪／縫合／加厚等 | Historical v3 comparison did not map full Fusion parity; current documented support is in [`usage.md`](../usage.md) |
| **MESH** | 網格修復／減面／轉換等 | Historical v3 comparison was limited; current documented mesh workflows are in [`usage.md`](../usage.md) |
| **SHEET METAL** | 鈑金 | Not assessed as a current exclusion by this historical comparison; consult [`usage.md`](../usage.md) |
| **TOOLS** | 外掛／公用工具 | 排除 |

---

## 3. 面板 → 指令 → 特徵／草圖物件

SOLID 分頁常見面板（名稱依 UI 本地化；API 以 panel `id` 為準）對應到公開 `features`／`sketches` 集合：

| 面板（概念） | 代表指令 | Fusion 物件（公開 API） | 本倉庫入口 |
|---|---|---|---|
| Sketch | Create Sketch、線／圓／矩形／樣條／投影… | `Sketches.add` → `Sketch`＋約束 | `scripts/phase3/sketch.py`／`solver.py` |
| Create | Extrude、Revolve、Sweep、Loft、Box… | `features.extrudeFeatures` 等 | `safe.extrude`／`revolve`／`sweep`／`loft`／`box`… |
| Modify | Fillet、Chamfer、Hole、Pattern、Shell、Combine、Press Pull… | `filletFeatures`／`chamferFeatures`／`holeFeatures`／pattern／`shellFeatures`／`combineFeatures`／`moveFeatures` | `safe.fillet_*`／`chamfer_*`／`hole`／`pattern_*`／`shell`／`boolean_*`／`press_pull` |
| Construct | Offset Plane、Axis、Point | construction 物件 | `safe.work_plane`／`work_axis`／`work_point`… |
| Assemble | Joint、As-Built Joint、Drive、Motion Link | Joint（七種）＋限制／連動 | `scripts/phase5/joints.py`（多元件／limits／motion link） |

草圖不是「面板上的一次性繪圖」：`Sketches.add(planarEntity)` 建立可重播的 Sketch 物件；輪廓再交給 `extrudeFeatures.addSimple`／`add` 變成 ExtrudeFeature。本倉庫對應：草圖是歷史重播節點（時間軸），擠出／旋轉只呼叫 `safe.py`。

---

## 4. 與現有 viewer（phase0–5）落差表

| Fusion Design 能力 | 公開 API／Help 說法 | 本倉庫現況（`safe.py`／phase1–5） | 落差 |
|---|---|---|---|
| SOLID 實體原語／擠出／旋轉／簡單掃掠 | `boxFeatures`／`extrudeFeatures`／`revolveFeatures`／`sweepFeatures` | 已有（含斜向擠出包裝） | 無重大落差 |
| 布林 Combine | `combineFeatures` | Viewer SO-006：穩定建立節點 body ID、明確 target + 一或多個 tool、Join／Cut／Intersect、Keep tools；底層使用 `boolean_*` | 一般用途的多實體流程已接；複合實體不拆成可分別編輯片段，仍非 Fusion 等同或原生 Mac 驗證 |
| Fillet | `filletFeatures` | `fillet_own_edges`／`fillet_by_ids` | 無重大落差 |
| **Chamfer** | `chamferFeatures` | **`chamfer_own_edges`／`chamfer_by_ids`（已接）** | **已清** |
| Shell／平面切割／Press Pull／Mirror | shell／split／move／mirror Features | 已有；usd→OCCT 以面重建／原語捷徑補橋 | 已清 silent cut／轉換缺口 |
| **Loft／Hole／Pattern** | `loftFeatures`／`holeFeatures`／pattern Features | **`loft`／`hole`／`pattern_rectangular`／`pattern_circular`（已接）** | **已清** |
| SURFACE／MESH 工具 | 對應分頁 panels | Historical v3 comparison only; consult `usage.md` for current workflows | No current-scope claim |
| **草圖＋約束** | `Sketches`＋幾何／尺寸約束 | phase3：線／圓／弧／矩形／多邊形／樣條／投影／建構；重合／水平垂直／平行／相切／線性／徑向／**同心**／**相等**；等式變數；剩餘 DOF／衝突約束 | **草圖約束已清** |
| **草圖編輯** | Trim／Extend／Offset／Fillet／Mirror | **Trim／Extend** 線段至交點；**Offset** 封閉輪廓；**草圖倒圓**；**Mirror** 跨建構線（軸上點焊接） | **草圖編輯已清** |
| **參數表／特徵運算式** | User Parameters / 特徵參數引用 | 文件級參數表（新增／改名／改值重播）；擠出距離／倒圓半徑／Pattern 數量等可填 `d1*2` | **參數化加深已清**（跨零件變數／完整 Fusion 參數 UI 仍不做） |
| **時間軸特徵樹** | Feature 可編輯／失敗停步 | 指令 DAG＋時間軸：**可改已提交參數並重播**；語意面／邊 query 跨上游編輯仍命中；失敗停步＋`failed_at`／last-good | **可編輯時間軸已清**（完整 Fusion 特徵樹 UI／rollback 分支仍不做） |
| 工作特徵 | construction planes／axes／points | phase4 齊全 | 無重大落差 |
| Rigid／Revolute／Slider／Cylindrical／**Ball** | Joint reference 七種之一 | phase5 開鏈 FK＋UsdPhysics；**Ball 三軸 RPY Drive**；**多關節 `drive_sequence`／motion study `arm_reach`** | **Ball 3-DOF＋Drive 序列已清** |
| **多元件／關節限制／Motion link** | 多 Component＋Joint limits＋Motion Link | **各自時間軸元件**→`assembly_from_components`；**Drive 超限即停**；**比例連動**（齒輪比 demo） | **組裝加深已清**（閉環／接觸仍不做） |
| **STEP／STL／USD 匯出** | 匯出實體／場景 | **OCCT STEP／STL**（讀回體積一致）；**USD＋UsdPhysics 關節**（可 `usdview`） | **匯出已清**（完整 `.f3d` 仍不做） |
| 文件存檔／再開 | Design document / `.f3d` | **Session JSON**（時間軸指令日誌 Save／Open；重播經 `safe.py`） | **session 存開已清**（完整 `.f3d` 不做） |
| **Pin-Slot** | 旋轉＋沿**不同**軸平移 | **`pin_slot`：RZ＋PX（已接）** | **已清** |
| **Planar** | 平面內兩平移＋法向旋轉 | **`planar`：`JointModelPlanar`（已接）** | **已清** |
| 閉環／Contact Set／PhysX／FEA | Drive／Contact 另述 | 閉環拒絕；無接觸／PhysX／FEA | 維持不做 |

一句話：公開 API 的 Design 組成是 **Workspace → Tab → Panel → Command → Sketch／Feature／Joint 物件**。本文件記錄的是 2026-11-24 的 owner 比較，不是目前倉庫能力或驗收範圍的權威來源；請以 [`usage.md`](../usage.md) 為準。本倉庫不宣稱 Fusion 等同。

---

## 5. 驗證入口

```text
python3 scripts/phase0/harness.py
python3 scripts/phase1/viewer.py --check
```

固體只准走 `scripts/phase0/safe.py`。關節只准走 `scripts/phase5/joints.py`（Pinocchio FK，不是 PhysX 彈簧）。
