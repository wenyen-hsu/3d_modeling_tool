# 以 NVIDIA usd-brep 打造 Fusion 360 級 CAD 的可行性計畫

> **User decision（2026-10-13）：** 範圍已縮為 Fusion 360 **Design 工作區建模**，不含 CAM、工程圖、協作、模擬（含 FEA）、渲染、電子。組裝改為後期「關節 + 驅動運動」（不進 MVP）。方案比較與主路徑（UsdPhysics + Pinocchio FK）見 [`fusion-modeling-scope.md`](fusion-modeling-scope.md) 第 6 節。本文件仍是完整核調研與原版對照，不自動改寫為窄範圍。

**版本：** 1.0  
**日期：** 2026-10-13  
**研究對象：** [NVIDIA-Omniverse/usd-brep](https://github.com/NVIDIA-Omniverse/usd-brep)（公開標籤 `v1.0.0`，commit `c9c5979`）  
**官方文件：** [nvidia-omniverse.github.io/usd-brep](https://nvidia-omniverse.github.io/usd-brep)  
**結論先行：** usd-brep **不能**單獨成為 Fusion 360。它是「精確 B-Rep 幾何核心 + OpenUSD 交換層」，不是 CAD 產品。以它當幾何底座做**窄範圍第一產品**可行；以它當唯一地基複製 Fusion 360（草圖約束、參數歷史、組裝關節、CAM、工程圖、雲端協作）則不可行。

---

## 1. 誠實裁決：Go / No-Go

| 目標 | 裁決 | 理由 |
|---|---|---|
| 用 usd-brep「長成 Fusion 360」 | **No-Go** | Fusion 的差異化在參數時間軸、2D 約束求解、組裝關節、CAM、工程圖與雲端資料模型。usd-brep 一項都沒有公開產品級 API。 |
| 用 usd-brep 當**幾何核心**，另建 CAD 應用 | **有條件 Go** | 穩定公開面已涵蓋實體／曲面建模原語、布林、掃掠、倒圓、抽殼、縫合、查詢、鑲嵌與 USD 往返。其餘必須自建或外購。 |
| 第一個可販售產品（12 個工程衝刺以內的合理範圍） | **Go，但必須縮範圍** | 可行產品是「USD 原生的直接／程式化實體建模器」，不是歷史參數 CAD。 |

**建議策略：** 把 usd-brep 當 Parasolid／OCCT 的開源替代核，而不是當 Fusion。第一產品只賣「精確實體 + USD 場景 + 腳本／AI 建模」。草圖約束與參數歷史放到後續階段，且要另選求解器與特徵樹，不要假裝 kernel 裡已有。

---

## 2. usd-brep 實際是什麼

### 2.1 目的

README 與 `AGENTS.md` 的定義一致：usd-brep 是獨立的 C++／Python **NURBS 邊界表示（B-Rep）實體建模函式庫**，並把精確幾何以自訂 USD `BrepArray` schema 進出 OpenUSD。它服務的是「精確固體 ↔ 渲染／數位孿生場景」，不是互動式 CAD 工作站。

Citation 檔也把它寫成 *Standalone C++ Library for Boundary Representation Solid Modeling*。資產生成文件甚至明確警告：純視覺資產不應經 `BrepArray` 往返，應在行程內用核心建幾何、最後只輸出 `UsdGeom.Mesh`。這說明專案自我定位是 **kernel + 交換**，不是編輯器。

### 2.2 分層架構（已落地）

```
SMLib          低階 C++ 核心：拓撲（Shell/Face/Edge/Vertex）+ 解析／NURBS 幾何 + 演算法
   ↓
SM_API         穩定 C 風格 C++ API（SmApi*）——對外建模主入口
   ↓
SM_API_USD     USD 檔案級匯入／匯出（.usda / .usdc / .usd）
BREP_STAGING / BREP_USD_DATA / USD_BREP_UTILS
               與核心無關的 BrepArray 打包、寫入、讀回、查詢
   ↓
SmPyLib        pybind11：模組名 _omni_solid；包裝名 usd_brep
HYDRA_USD_BREP Hydra 外掛：在 usdview 把 BrepArray 鑲嵌成暫時網格
```

核心概念：

- **B-Rep：** `SmBrep → SmShell → SmFace（修剪曲面）→ SmEdge → SmVertex`，含鄰接拓撲。
- **幾何：** 解析面（平面、圓柱、圓錐、球面、環面）與 NURBS；布林／倒圓不必先把所有輸入轉成 NURBS。
- **鑲嵌：** 精確 B-Rep → `PolyBrep` 多邊形，由弦高、角度、最大邊長、長寬比控制。
- **Context：** 行程級預設 `SmContext`。出貨組態下，**操作單執行緒**；並行要用多行程，不能在同一行程多執行緒呼叫 `SmApi*`。

Kernel 內部另有 `SmAssembly`（剛性層級實例樹）、`SmFeature`（defeature／重建測試）、鈑金彎折／展開（`SmSpaceBend`、`SmUnbendVolume`）。這些**不在**穩定 `SM_API`／`usd_brep` 公開面，不能當成產品功能。

### 2.3 B-Rep-in-USD 範圍

實作的是 NVIDIA **omniSolid** 無碼（codeless）schema，權威檔為 `source/schema/omniSolid/resources/schema.usda`。`BrepArray` 繼承 `Gprim`，用扁平 packed arrays 存多個 B-Rep：

- 拓撲：brep / region / shell / faceuse / face / loop / edgeuse / edge / wireEdge / vertex
- 幾何 API：NURBS、直線、圓、橢圓；平面、圓柱、圓錐、球面、環面
- 支援流形固體、非流形、薄殼、線框；區域分為 `solidRegion` / `voidRegion`
- Hydra 外掛只產生**暫時**顯示網格，不回寫 mesh prim
- **不支援**時間取樣的 B-Rep 幾何；USD 變換與可見性動畫可以
- 往返會正規化：每實體公差收斂成單一 B-Rep 公差、非 NURBS 曲線被轉換、未夾緊節點可能被正規化、解析面的 UV trim 可能省略。關閉 healer **不會**關掉這些轉換

Schema **不是**官方 OpenUSD。倉庫 `proposals/` 保存 AOUSD Geometry WG 的 *UsdSolid* 草案（[OpenUSD-proposals#109](https://github.com/PixarAnimationStudios/OpenUSD-proposals/pull/109)，2026-09-16 擷取時狀態為 Draft，前綴 `prelimUsdSolid`）。執行期 schema 仍是 `omniSolid`，與未來官方 schema 可能分叉。

Kernel-agnostic 的 `BREP_STAGING` 設計讓 OCCT `.brep` 或其他 CAD 適配器寫入同一套 `BrepArray`。目前倉庫內的適配器是 **OCCT `.brep` 雙向轉換**，不是 STEP／IGES／JT 產品翻譯器。

### 2.4 成熟度

| 訊號 | 事實（2026-10-13） |
|---|---|
| 公開發布 | `v1.0.0`，2026-10-08／09；Changelog 只有「首次公開」 |
| 倉庫年齡 | GitHub 建立於 2026-10-08；版權年為 2020–2026（內部歷史更長） |
| 社群 | 約 646 stars、53 forks、7 watchers；**不接受外部程式碼貢獻** |
| Issue | 3 個未關：鏡像布林 silently drop、跨 B-Rep fillet 破壞另一個物件、斜向 `linear_sweep` 產出零體積非流形 |
| 已知缺陷（`KNOWN_ISSUES.md`） | `remove_fillet` 回成功但不刪；`heal_brep` 失敗仍報成功；週期面／極點 healing 錯誤；倒圓旁三角形法線反轉；圓修剪面面積／體積誤差可觀；畸形 BrepArray 可能使 import **崩潰**；他廠（含 OCCT UsdSolid）的 UV trim 可能無法正確匯入 |
| 測試面 | C++／Python 往返、Hydra、SM_API、OCCT 轉換、驗證器；有開發用 Qt／PyVista GUI，不是終端使用者 CAD |
| 並發 | 出貨建置單執行緒；TBB 用於部分路徑但多數平行碼被關掉 |
| 平台 | Linux x86_64／aarch64、Windows x86_64 一等公民；macOS 僅 Apple Silicon 本機、Packman USD 不完整 |

**成熟度判斷：** 作為「可編譯、可 pip 安裝的 1.0 kernel」可用；作為「工業級 CAD 核」仍屬早期公開。布林與倒圓已有真實使用者回報靜默錯誤——這對參數重播是致命的。

### 2.5 授權

- **主授權：** Apache License 2.0（NVIDIA CORPORATION & AFFILIATES, 2020–2026）
- **可商業使用、可閉源衍生、含專利授權**；對 NVIDIA 提專利訴訟會終止該專利授權
- `repo.sh`／`repo.bat`／repoman bootstrapper 為 MIT
- OpenUSD 25.11 為 Tomorrow Open Source Technology License 1.0（Apache 變體，商標條款不同）
- 其他：oneTBB（Apache-2.0）、hwloc（BSD-3）等，見 `THIRD_PARTY_NOTICES.md`
- **商標：** Apache 不授 NVIDIA／Omniverse 商標；產品名稱不能暗示官方產品
- 專案目前不收 PR；安全問題走 `SECURITY.md`

商用產品可以靜態／動態連結並再發行，但必須保留 NOTICE、標明修改，且不能把上游缺陷當自己的品質保證。

### 2.6 依賴

**執行／建置（Packman 自動拉取）：**

- OpenUSD 25.11（wheel 內建；與同版本 `usd-core` 同行程會撞符號。文件稱可與 `usd-core` 26.8 共存於 Linux）
- CPython **3.12 only**
- pybind11、premake、NVIDIA `repo_*` 工具
- 主機編譯器：Linux `build-essential`；Windows VS 2019／2022 + MSVC v142 + Windows SDK + VC++ Redistributable
- Hydra／usdview：PySide6、PyOpenGL
- 開發 GUI：PySide6、PyVista、VTK、NumPy（`uv` lock）
- OCCT：`.brep` 轉換工具鏈（`source/OCCT_BREP_IMPORT`／`EXPORT`），不是公開 `usd_brep` 建模 API 的一部分

**公開 I/O 實際支援：**

| 格式 | 狀態 |
|---|---|
| USD `.usda`／`.usdc`／`.usd`（omniSolid `BrepArray`） | 一等，公開 API |
| `UsdGeomMesh` ↔ `PolyBrep` | 一等，公開 API |
| 原生 `.smb`（ASCII／二進位）與 part container | `SmApiReadBrepFromFile`／`Write`／`ReadPartFromFile` |
| OCCT `.brep` | 工具／轉換層，非 `usd_brep` 主 API |
| STEP／IGES／JT | README 僅列為 Git LFS **測試夾具**；穩定 API **沒有** STEP／IGES／JT 翻譯器。Kernel 內有 IGES 風格 NURBS 工具與 STEP 參數化，不是檔案產品 |

### 2.7 公開 API 地圖

**Python（建議入口 `import usd_brep`，須在開啟任何 USD stage **之前** import，以註冊 omniSolid plugin）：**

| 子模組 | 能力 |
|---|---|
| `primitives` | 盒、球、錐、柱、環、平面、金字塔、部分解析體、skin／blend／swung |
| `curves` | 線、圓、弧、螺旋、橢圓、矩形、正多邊形、B-spline 逼近／插值、偏移、投影、升降 UV |
| `surfaces` | 控制點／角點／有序／隨機點、直紋、旋轉、偏移、擠出、掃掠、蒙皮、平面面 |
| `booleans` | 聯集／差／交／merge、2D 布林、CSG postfix 樹、非流形布林 |
| `sweeps` | 直線／旋轉／拔模／管／沿路徑／重複、非流形掃掠 |
| `fillets` | 等徑／變徑倒圓、倒角、面－面 fillet、預覽；`remove_fillet` 已知壞掉 |
| `offset` | 偏移、抽殼、輪廓偏移 |
| `stitching` | 縫成固體／殼、法線統一 |
| `brep_ops` | `turn_to_nurbs` |
| `cutting` | 平面切割、投影、修剪、剪影 |
| `intersect` | 曲線／曲面／面／B-Rep 相交 |
| `transforms` | 平移、旋轉、縮放、placement |
| `queries` | 體積、面積、bbox、最近點、流形連接、質量屬性、拓撲走訪 |
| `heal` | `heal_brep`（成功碼不可信） |
| `poly` | 多邊形布林 |
| `io` | `.smb` 讀寫、part 讀取 |
| `usd` | `import/export/append` B-Rep 與 mesh、`heal_file`、`tessellate_file` |

**C++：** `SmApiPrimitives.h`、`SmApiBrep.h`、`SmApiCurves.h`、`SmApiSurfaces.h`、`SmApiFillets.h`、`SmApiQueries.h`、`SmApiHeal.h`、`SmApiImportExport.h`、`SmApiIntersectors.h`、`SmApiPolygons.h`、`SmApiTrimmedSurfaces.h`、`SmApiUsd.h`。

**語意要注意：** 多數布林是 *Consumes*（輸入所有權轉移）；倒圓／變換是 *Mutates*。Python 必須先 `copy()` 才能保留原件。這與 Fusion 的「特徵不摧毀輸入」完全不同。

安裝：`pip install usd-brep`；驗證 extra：`pip install "usd-brep[validation]"`（Linux aarch64 無 `usd-core`，此 extra 不可用）。

---

## 3. Fusion 360 功能對照

下表以 Fusion 360 終端使用者能力為準，對 usd-brep **加上**它明確依賴的週邊（OpenUSD、Hydra、OCCT `.brep` 工具）。「週邊」不包含尚未寫的產品程式。

| Fusion 能力 | usd-brep + 週邊能給什麼 | 不能給什麼 | 缺口規模 |
|---|---|---|---|
| **2D 草圖** | 曲線原語（線、圓、弧、矩形、多邊形、樣條）；`boolean_2d`、輪廓偏移、`create_planar_faces` | 草圖平面、網格捕捉、建構幾何、投影邊、草圖尺寸、封閉輪廓偵測 UI | 整套草圖引擎都要自建 |
| **幾何／尺寸約束** | 無。文件裡的 “constraint” 指 schema／鑲嵌／混合連續性，不是 2D 約束求解 | 重合、平行、水平、相切、等式、變數驅動尺寸 | 需獨立 2D solver（如 SolveSpace 衍生、或商業核） |
| **參數歷史／時間軸** | `evaluate_csg_tree` 可重播布林 postfix；GUI 只有腳本原始碼歷史。Kernel 有未公開的 `SmFeature` defeature 測試 | 可編輯特徵樹、參數捲動、失敗特徵、Rollback、直接建模與歷史混用 | 整套 DAG／重播／選取持久化都要自建。Kernel 布林靜默失敗會讓重播不可信 |
| **實體建模** | 強：原語、擠出／旋轉／掃掠／管、布林、倒圓倒角、抽殼、切割、縫合、healing | 薄壁穩定性、Hole 精靈、執行緒、塑膠件／鑄造特徵、可靠 Remove Face | 中：核心運算在，產品化與穩定性不足 |
| **曲面** | NURBS 建立、直紋／蒙皮／掃掠／旋轉、修剪、面－面 fillet、stitch | 控制點雕塑、T-spline／Form、Class-A 連續性工作流程、面匹配 UI | 中到大：核有曲面，沒有工業曲面工具 |
| **直接建模** | 變換、切割、布林、stitch；拓撲查詢可做選面 | Push/Pull、Offset Face 與相鄰面自動延伸、認識孔／倒圓並編輯 | 中：可做「破壞性直接編輯」，不是 Fusion 的識別式直接建模 |
| **組裝** | USD 組合、reference、native instancing、xform；kernel `SmAssembly` 僅剛性實例樹且未公開 | 關節、運動學、接觸、干涉即時、分解圖、BOM | 大：場景圖 ≠ 機械組裝 |
| **CAM** | `convert_to_lines_and_arcs` 註解提到下游 CAM；平面剖切、質量屬性 | 刀具、刀路、後處理、機台模擬、製造工作區 | 整套 CAM 生態 |
| **2D 工程圖** | 平面投影曲線、剪影曲線 | 視圖、標註、公差、標題欄、ISO／ASME、與 3D 關聯更新 | 整套繪圖模組 |
| **協作** | USD 層、variant、reference 適合作為**檔案**協作載體；`heal_file` 會保留層、reference、instancing、材質 | 雲端專案、版本、權限、評論、即時共同編輯、帳號體系 | 整套後端。USD 是格式，不是 Fusion Team |
| **檔案格式** | 寫：USD B-Rep、USD mesh、`.smb`。讀：同上 + OCCT `.brep` 工具。顯示：任何 Hydra renderer | Fusion `.f3d`、STEP、IGES、SAT、Parasolid `.x_t`、DWG／DXF、Inventor／SolidWorks 原生、3MF 製造語意 | 大。工業互通必須另接 OCCT STEP 或商業翻譯器 |
| **網格／T-spline** | `PolyBrep` 布林、鑲嵌、匯入 `UsdGeomMesh` | 網格修復產品、逆向、生成式設計、T-spline | 大 |
| **模擬／渲染／電子** | 無（渲染可接 Omniverse／Hydra，但不是本庫） | Nastran、CFD、電子、動畫、渲染工作區 | 超出範圍 |

**一句話：** usd-brep 覆蓋 Fusion **實體工作區裡「核已經算完」的那一層**，而且只覆蓋一部分，品質未達 Parasolid。Fusion 其餘 70–80% 產品面積不存在。

---

## 4. 架構建議

### 4.1 usd-brep 適合成為什麼的地基

適合作**唯一幾何真相**（in-memory `SmBrep`），以及**精確幾何的 USD 交換格式**（`BrepArray`）：

1. 建模核呼叫（建立、布林、掃掠、倒圓、查詢）
2. 顯示用鑲嵌（`tessellate` → Hydra／自有 viewport）
3. 把結果寫進 omniSolid USD，供 Omniverse、usdview、數位孿生管線
4. 用 OCCT `.brep` 橋接現有 OCCT 工具（過渡期）

**不要**把 USD `BrepArray` 當即時編輯表示。官方資產文件寫明往返有延遲與公差塌縮。編輯迴圈應留在 `SmBrep`；USD 是存檔、互通、顯示與協作快照。

### 4.2 必須另建的層

```
┌─────────────────────────────────────────────────────────────┐
│  產品 UI：文件、瀏覽器、標記、指令、屬性、雲端              │
├───────────────┬───────────────────────────┬─────────────────┤
│  2D 草圖 +    │  特徵樹 / 參數歷史 DAG    │  組裝求解       │
│  約束求解器   │  選取持久化 / 命名面     │  關節 / 運動學  │
├───────────────┴───────────────────────────┴─────────────────┤
│  應用服務：單位、材料、參數變數、錯誤恢復、Undo              │
├─────────────────────────────────────────────────────────────┤
│  幾何轉接器：SmBrep ↔ 特徵重播；選取 ID；失敗報告            │
├─────────────────────────────────────────────────────────────┤
│  usd-brep / SMLib          │  互通：OCCT STEP 或商業核      │
│  （精確 B-Rep 核）         │  Hydra / 自有 viewport          │
├─────────────────────────────────────────────────────────────┤
│  OpenUSD 組合（組裝場景、層、variant、材質）                 │
└─────────────────────────────────────────────────────────────┘
```

| 層 | 建議 | 為何不能靠 usd-brep |
|---|---|---|
| **幾何核** | usd-brep `SM_API`／`usd_brep` | 這是它的本業 |
| **約束求解** | 另選 2D solver；3D 組裝再選一顆。不要用 SMLib 的曲面「constraint」API 充數 | 公開 API 沒有草圖約束 |
| **特徵樹** | 自建不可變 DAG：節點 = 操作 + 參數 + 選取查詢；重播呼叫 `copy()` + 純函式包裝 | Kernel 是破壞性／消耗性的；沒有 rollback |
| **選取持久化** | 自建：面／邊 ID（拓撲命名、或參數空間指紋）。USD 往返會改拓撲 | 往返正規化會弄斷「那條邊」 |
| **UI／Viewport** | 短期：Hydra + usdview 或擴充 `tools/smlib_gui`（Qt + PyVista）。產品：自有 viewport，精確邊 overlay + 鑲嵌面 | GUI 是開發工作台，不是 CAD UI |
| **組裝** | 用 OpenUSD Xform／instance 當場景圖；關節與 DOF 自建 | `SmAssembly` 未公開，且只是剛性樹 |
| **互通** | STEP／IGES：走 OCCT `STEPControl_Reader` 再經現有 `.brep` 橋，或買 Hoops／Spatial。DWG：另案 | 穩定 API 只有 USD 與 `.smb` |
| **CAM／工程圖** | 完全獨立產品線；可讀同一 `SmBrep` | 零重疊 |
| **協作** | USD 層當 diff 友好格式；權限與即時編輯自建後端 | 庫不管多使用者 |

### 4.3 不建議的架構

- **只在 USD 上建模**（每個倒圓都寫 stage）：慢，而且會丟公差與 trim。
- **把 kernel 當特徵樹**：布林消耗輸入、fillet 就地改、healing 會改拓撲。
- **用多執行緒加速核**：文件禁止。吞吐靠行程池。
- **承諾官方 UsdSolid 互通**：草案未入 OpenUSD；他廠 BrepArray 已有已知匯入缺陷。
- **fork 上游當產品核而不設相容測試：** 專案不收外部貢獻，bugfix 只能自己扛。

---

## 5. 現實的第一產品與分期

### 5.1 第一產品（應做）

**定位：** 「USD 原生精確實體建模器」——給數位孿生、機器人、AI-to-CAD、程式化零件，**不是**給改機械圖的工程師取代 Fusion。

**必備：**

- 文件 = OpenUSD stage + 內部 `SmBrep` 工作副本
- 原語、輪廓曲線、擠出／旋轉／掃掠、布林、倒圓、抽殼、移動
- Viewport：鑲嵌著色 + B-Rep 邊；選面／邊
- 腳本 API（直接暴露 `usd_brep`）與可重播的**應用層**巨集（不要假裝是參數 CAD）
- 匯出：omniSolid USD、STL／OBJ（經 tessellate）、`.smb`
- 匯入：USD BrepArray、mesh、OCCT `.brep`
- 每個破壞性操作後驗證 `is_manifold_solid()` 與體積單調性（社群已在 [keel](https://github.com/amywork777/keel) 對 1.0.0 布林做這種防護）

**刻意不做：** 約束草圖、可編輯時間軸、組裝關節、CAM、工程圖、雲端多使用者、STEP 認證。

### 5.2 分期（依依賴，不估日曆）

**第 0 期 — 核驗證**  
用真實零件語料壓測布林、斜向掃掠、鏡像、倒圓、healing。為 issue #1–#3 與 `KNOWN_ISSUES.md` 建回歸。沒過就不進 UI。

**第 1 期 — 直接建模 MVP**  
第 5.1 節產品。單零件。行程內核 + Hydra／Qt viewport。存 USD。

**第 2 期 — 應用層歷史**  
在應用層記錄操作，而不是 kernel 特徵。參數變更 = 從根重播。選取用幾何查詢，不用指標。這是「可參數化的腳本」，還不是 Fusion 時間軸。

**第 3 期 — 草圖 + 2D 約束**  
接入獨立 solver。草圖輸出曲線，再餵 `linear_sweep`／`rotational_sweep`。先做重合／水平／垂直／平行／尺寸。

**第 4 期 — 組裝場景**  
USD 組裝 + 自建 mate。干涉用 `brep_relationship`／距離。運動學另選庫。

**第 5 期 — 工業互通**  
OCCT STEP 讀寫經 `.brep` 橋，或商業翻譯器。對目標客戶的 STEP 語料做圓整與 healing 評測。

**第 6 期 — 工程圖或 CAM（二選一，不要同時）**  
兩者都是另一個產品。工程圖較接近既有投影／剪影 API；CAM 較能變現，但與核重疊更少。

**不要排進路線圖（除非另開公司級專案）：** T-spline、生成式、電子、Nastran、即時多人、Fusion 檔案相容。

---

## 6. 風險、缺口、替代方案

### 6.1 關鍵風險

1. **核正確性。** 公開 5 天就有靜默布林錯誤、fillet 破壞無關物件、斜向掃掠崩潰拓撲。參數 CAD 會把這些放大成「整棵樹算錯還顯示成功」。
2. **單執行緒 + 行程隔離。** 互動重播與背景 tessellation 都要多行程；記憶體與 IPC 成本高。Hydra 可並行鑲嵌多個 BrepArray，但那是顯示，不是建模。
3. **Schema 政治。** 產品綁 omniSolid；官方 UsdSolid 一旦落地可能不相容。他廠 BrepArray 匯入已不完整。
4. **往返損失。** 特徵選取與 per-entity 公差無法安全經過 USD 活下來。
5. **治理。** 不收 PR。上游修 bug 的節奏不受你控制；fork 的維護成本接近「自有核」。
6. **平台。** Python 3.12 only；macOS 次等；wheel 與 `usd-core` 25.11 衝突。
7. **授權／商標。** Apache-2.0 友善商用，但不能當 NVIDIA 官方 CAD，也沒有工業核那種商業 SLA。
8. **隱藏核能力。** 組裝、鈑金、feature executive 存在於 `source/SMLib` 但未穩定包裝。依賴它們等於依賴未支援內部 API。
9. **驗證器腳本假設原始碼 checkout**；發行包路徑是已知陷阱。

### 6.2 與替代核比較

| | **usd-brep / SMLib** | **Open CASCADE (OCCT)** | **Parasolid / ACIS** |
|---|---|---|---|
| 授權 | Apache-2.0 | LGPL-2.1（動態連結友善；靜態／修改要注意） | 商業、高授權費 |
| CAD 生態 | 新、NVIDIA／USD 向 | FreeCAD、許多開源 CAM／STEP | SolidWorks、NX、Fusion（Parasolid） |
| STEP／IGES | 無公開產品 I/O | 內建、成熟 | 內建、最成熟 |
| USD B-Rep | **最完整的公開實作** | 需自寫或經本倉庫橋 | 需自寫 |
| 草圖／歷史 | 無 | 無（FreeCAD 自建） | 無（主機應用自建） |
| 品質預期 | 1.0 公開，已知靜默 bug | 久經戰場，仍有邊角 | 工業基準 |
| 適合 | USD／Omniverse 優先、開源授權單純 | 開源 CAD、STEP 互通 | 要與主流 CAD 對打的完整產品 |

**務實組合：**

- **USD／數位孿生優先：** usd-brep 當核，OCCT 只當 STEP 閘道（已有 `.brep` 橋）。
- **要開源 Fusion 替代：** 不要從 usd-brep 開始。從 OCCT + 既有草圖／歷史（FreeCAD 架構教訓）開始，必要時再加 USD mesh／未來 UsdSolid。
- **要商業上對打 Fusion：** 授權 Parasolid 或 ACIS，把預算留給應用層；usd-brep 當 USD 匯出後端，不當主核。
- **雙核：** 編輯用 usd-brep，互通用 OCCT。代價是兩套公差與 healing。

SolveSpace、nlib、OpenNURBS 都太窄，不能當固體核。

---

## 7. 給決策者的建議

1. **不要**批准「在 usd-brep 上做 Fusion 360」當單一專案。範圍差一個完整 CAD 平台。
2. **可以**批准「USD 原生精確建模器」，核用 usd-brep，明確排除約束、歷史、CAM、工程圖。
3. 第 0 期先量核：鏡像布林、斜向掃掠、倒圓、healing、他廠 USD。過不了就改 OCCT 當主核、usd-brep 只做 USD 寫出。
4. 特徵樹若要做，必須是應用層，並假設核會靜默失敗。
5. 把 STEP 當獨立工作流，不要等 usd-brep 長出翻譯器。
6. 法律：Apache-2.0 可出商業產品；保留 NOTICE，避開 NVIDIA 商標，規劃 fork 維護。

**最終一句：** usd-brep 是 2026 年最認真的開源「B-Rep ↔ USD」棧，也是可用的 NURBS 固體核。它是 Fusion **底下**那一層的候選，不是 Fusion。把它當核可以做出與眾不同的 USD-first 建模工具；把它當產品平台則會在草圖、歷史、組裝與製造上失敗。

---

## 8. 研究依據

以 2026-10-13 對 `https://github.com/NVIDIA-Omniverse/usd-brep.git` 的 shallow clone（`v1.0.0` / `c9c5979`）為準，並核對 GitHub API 與官方文件站。

| 來源 | 用在 |
|---|---|
| `README.md`, `AGENTS.md`, `.agents/docs/OVERVIEW.md` | 目的、分層、建置 |
| `.agents/docs/usd_brep_libraries.md`, `schema-contract.md` | BrepArray 範圍 |
| `.agents/operations/INDEX.md`, `usd_import_export.md`, `concurrency.md` | API 與並發 |
| `source/SM_API/inc/*.h`, `source/SM_API_USD/inc/SmApiUsd.h` | C++ 公開面 |
| `source/SmPyLib/stubs/usd_brep/*.pyi`, `tools/pyproject/README.md` | Python 公開面 |
| `KNOWN_ISSUES.md`, GitHub issues #1–#3 | 成熟度與正確性 |
| `LICENSE`, `THIRD_PARTY_NOTICES.md`, `CONTRIBUTING.md` | 授權與治理 |
| `proposals/UsdSolid/README.md`, OpenUSD-proposals#109 | Schema 標準化狀態 |
| `source/HYDRA_USD_BREP/README.md`, `tools/smlib_gui/README.md` | 顯示／UI 現況 |
| `.agents/skills/usd-brep-occt-translation/SKILL.md` | OCCT 橋，非 STEP |
| `source/SMLib/inc/SmAssembly.h` 等 | 未公開內部能力 |

本文件只做可行性規劃，不含產品實作。
