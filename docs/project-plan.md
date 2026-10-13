# 3D Modeling Tool 完整產品計畫

**版本：** 1.0  
**日期：** 2026-10-13  
**對象：** 之後 Cursor 與 Claude 從同一份檔開工  
**本文件是產品路線圖。** 核調研不重做；細節以底下兩份為準，且不得與之矛盾：

- 範圍與分期（含第 5 期關節）：[`fusion-modeling-scope.md`](fusion-modeling-scope.md)
- usd-brep 核能力、授權、已知缺陷：[`fusion360-feasibility-plan.md`](fusion360-feasibility-plan.md)

可行性計畫第 5.2 節較早的「第 4 期組裝場景／第 5 期 STEP／第 6 期工程圖或 CAM」**已被範圍文件取代**。以本文件與範圍文件的第 0–5 期為準。

---

## 1. 一句話

用 **NVIDIA usd-brep 當幾何核**，做 **Fusion 360 Design 工作區**那種零件建模，不是做整個 Fusion。第一個可出貨產品是 **無約束、單零件、精確實體**。下一步立刻做 **第 0 期核驗證**，沒過閘就不要做 UI。

---

## 2. 產品是什麼、不是什麼

### 2.1 是什麼

「Fusion 360 建模」在此只指 Design 工作區裡做零件形狀的能力：草圖、約束、時間軸、實體／曲面、直接編輯、工作特徵；後期再加 **關節 + 驅動運動**。對照用終端使用者任務，不用 kernel 術語。

核是 usd-brep（`v1.0.0`／`c9c5979`）：精確 NURBS B-Rep + OpenUSD `BrepArray` 交換。它是 Parasolid／OCCT 那一層的開源替代，**不是** CAD 產品。工作副本留在行程內 `SmBrep`；USD 只負責存檔與顯示。

### 2.2 明確排除（不再進路線圖）

CAM、2D 工程圖、雲端協作、模擬（含 FEA）、渲染、電子。

也不做：鈑金展開、塑膠件精靈、執行緒規格庫、T-spline／Form、網格逆向、生成式設計、STEP 認證、Fusion `.f3d` 相容。這些不是「有草圖＋實體就順便有」。

### 2.3 Go / No-Go（已定）

| 目標 | 裁決 |
|---|---|
| 用 usd-brep 單獨長成 Fusion Design | **No-Go**（沒有 2D solver、特徵樹、關節 API） |
| usd-brep 當幾何核，自建草圖／歷史／後期關節 | **有條件 Go** |
| 第一產品就承諾「改尺寸整棵樹更新」 | **No-Go**（那是第 2–3 期） |
| 第 5 期 UsdPhysics 關節 + 開鏈驅動 | **有條件 Go**（當運動學，不當 PhysX／接觸） |
| 第 5 期接觸／碰撞／剛體動力學／FEA | **No-Go** |

---

## 3. 第一產品（= 第 1 期）

**定位：** 單零件、USD 原生的精確 B-Rep 建模器。使用者用原語與無約束輪廓做出可倒圓、可抽殼的固體，存成 omniSolid USD。不是「打開就能當 Fusion Design」，也沒有關節。

**要有：**

- 行程內 `SmBrep` 工作副本；USD 不當即時編輯格式
- 原語、無約束輪廓、擠出／旋轉／掃掠、布林、倒圓、抽殼、移動、平面切割
- 最少工作特徵：世界平面 + 從面偏移的建構平面
- Viewport：鑲嵌著色 + B-Rep 邊，可選面／邊
- 應用層指令記錄（可重播巨集），**不要標成參數時間軸**
- 匯出 USD／`.smb`／經鑲嵌的 STL；匯入 USD BrepArray、mesh、OCCT `.brep`
- 每個破壞性操作後檢查流形與體積（鏡像布林、斜向掃掠、跨件 fillet 已知會靜默錯）

**不要有：** 約束求解、可編輯特徵樹、組裝／關節／驅動、孔規格庫、T-spline、STEP 認證、接觸模擬、FEA，以及第 2.2 節已排除項。

---

## 4. 分期 0–5

只排 Design 建模依賴，不估日曆。草圖與歷史必須在關節之前。單零件歷史穩定，才開第 5 期。

### 第 0 期 — 核驗證（必過閘；現在立刻做）

壓測布林、鏡像、斜向掃掠、倒圓、healing。為可行性計畫所列 issue #1–#3 與 `KNOWN_ISSUES.md` 建回歸。沒過就停在腳本工具，或改核（可行性計畫：改 OCCT 當主核、usd-brep 只做 USD 寫出）。

**完成定義：** 回歸能穩定重現已知缺陷；破壞性操作有流形／體積斷言；沒有「API 回成功但幾何是錯的」卻被當成通過。

### 第 1 期 — 直接建模 MVP = 第一產品

第 3 節。單零件、無約束輪廓、核運算、viewport、USD 存檔。無關節。

### 第 2 期 — 應用層歷史（仍不是 Fusion 時間軸）

指令 DAG：節點 = 操作 + 參數 + 選取查詢。改參數從根重播。選取用幾何查詢，不用指標、不存 USD index。這是可參數化的巨集；UI 不要叫「時間軸」，直到第 3 期草圖也接上。Kernel 是消耗性／就地修改，必須 `copy()` 再重播。

### 第 3 期 — 草圖 + 2D 約束（最大一塊）

外接獨立 2D solver（例如 SolveSpace 衍生或商業核）。先做重合、水平／垂直、平行、相切、線性／徑向尺寸。草圖輸出曲線，再餵擠出／旋轉。欠約束拖曳與過約束診斷是這期完成定義。**第 3 期之前不能宣稱 Fusion 級草圖。**

### 第 4 期 — 工作特徵齊全 + 直接編輯加強

完整平面／軸／點；草圖與特徵可引用它們。Press/Pull 若要做，在歷史穩定後再做。**單零件歷史在此期結束時必須穩定——這是第 5 期的閘。**

### 第 5 期 — 關節 + 驅動運動

前置：第 2 期歷史可用，第 4 期單零件穩定。

- 多零件元件 + USD Xform／instance
- **UsdPhysics** 關節 prim 為檔案真相（`PhysicsFixedJoint`／`RevoluteJoint`／`PrismaticJoint`／`SphericalJoint`，可加 `PhysicsDriveAPI` 存目標）
- **Pinocchio** 開鏈 `forwardKinematics(model, data, q)`，把 `data.oMi` 寫回各元件 Xform
- 第一批對標 Fusion：Rigid、Revolute、Slider；Cylindrical 用共軸 revolute+prismatic 或 D6 近似
- Drive = 掃 `q` 的上下限與步數（Fusion Drive Joint），**不是** PhysX 彈簧力步進
- 閉環（四連桿）列加項；做不到就明講「僅開鏈」
- **不做：** 接觸集、碰撞回應、摩擦、重力、PhysX 動力學、FEA

備援求解器是 Drake MultibodyPlant 的運動學 API，不是 SceneGraph 接觸。v1 不上完整接觸動力學引擎。

**不再排程：** CAM、工程圖、雲端協作、FEA／結構模擬、渲染、電子、T-spline、生成式、`.f3d`。接觸動力學不當第 5 期完成定義。STEP 互通若日後要做，另開，不當本路線圖第 5 期。

---

## 5. 核與應用層怎麼切

usd-brep 已能算「輪廓已經是曲線之後」的實體／曲面。必須自建的是：

| 層 | 誰負責 |
|---|---|
| 幾何核（原語、擠出／旋轉／掃掠、布林、倒圓、抽殼、查詢、鑲嵌、USD 往返） | usd-brep |
| 草圖平面、繪圖工具、2D 約束 solver | 自建（第 1 期先無約束；第 3 期接 solver） |
| 特徵 DAG、rollback、選取持久化 | 自建（第 2 期巨集 → 第 3 期才像時間軸） |
| 工作特徵圖、viewport、Undo | 自建 |
| 關節 schema + FK | UsdPhysics 作者 + Pinocchio（第 5 期） |

公開 `SmFeature`、`SmAssembly`、鈑金內部 API **不能**當產品功能。不要把 USD `BrepArray` 當即時編輯表示。出貨建置核操作單執行緒；吞吐靠行程池。

已知正確性風險（第 0 期必須面對）：鏡像布林 silently drop、跨件 fillet 破壞他件、斜向掃掠零體積非流形、`remove_fillet`／`heal_brep` 成功碼不可信。參數重播會放大這些靜默錯誤。

---

## 6. 現在立刻做什麼

**開工 = 第 0 期核驗證。** 不要同時開 UI、草圖 solver、特徵樹或關節。

建議順序：

1. 固定 usd-brep `v1.0.0`／`c9c5979`，能在本機（優先 Linux／Windows；macOS 是次等平台）呼叫 `usd_brep`。
2. 針對 issue #1–#3 與 `KNOWN_ISSUES.md` 寫最小回歸：布林、鏡像、斜向掃掠、倒圓、healing。
3. 每個破壞性呼叫後斷言流形與體積；API 回成功不算通過。
4. 閘通過後才進第 1 期（viewport + 無約束單零件指令）。

---

## 7. 文件地圖

| 檔案 | 角色 |
|---|---|
| **本檔 `docs/project-plan.md`** | 完整產品計畫；Cursor／Claude 的起點 |
| `docs/fusion-modeling-scope.md` | Design 範圍、第 0–5 期細節、關節方案比較 |
| `docs/fusion360-feasibility-plan.md` | 核調研、API、授權、風險、原版 Fusion 對照 |
| `usage.md` | 這三份怎麼讀 |
| `README.md` | 倉庫一句話 |

衝突時：範圍文件與本計畫優先於可行性計畫裡已過時的分期編號。核事實以可行性計畫為準。
