# 下一步計畫（腳本層修好四個基本操作之後）

**版本：** 1.5  
**日期：** 2026-11-01  
**不矛盾：** [`project-plan.md`](project-plan.md)、[`fusion-modeling-scope.md`](fusion-modeling-scope.md)、[`fusion-design-composition.md`](fusion-design-composition.md)、[`phase-0-kernel-validation.md`](phase-0-kernel-validation.md)  
**核：** 仍是 usd-brep `==1.0.0`。不能向上游提 PR，也不換核。

---

## 1. 現在真實到哪裡

第 0 期驗證已完成：issue #1–#3 與 `remove_fillet` 假成功穩定重現，靜默錯不當通過。**第 1–5 期已在 viewport。** 關節七種 Fusion 類型皆可作者／驅動（開鏈）：Rigid／Revolute／Slider／Cylindrical／**Pin-Slot**／**Planar**／Ball（Ball 仍單軸掃角）。固體仍只經 `safe.py`。

組成對照見 [`fusion-design-composition.md`](fusion-design-composition.md)（僅公開 Autodesk API／Help）。

使用者要先把「基本操作」在腳本 API 做對。我們沒有改 NVIDIA 核，只改**我們的呼叫路徑**：

| 使用者要的操作 | 核的靜默錯 | 腳本 API 現在怎麼做 | 斷言 |
|---|---|---|---|
| 鏡像／對稱聯集 | `boolean_union(a, scale(a,(-1,1,1)))` 丟半邊、仍 `manifold=True` | **禁止**反射縮放。真 Mirror：OCCT `gp_Trsf.SetMirror` 過任意平面，再 fuse。`symmetric_union` 的 rotate180 仍可用 | 官方件體積 ≈ 3913.17，bbox 對平面對稱 |
| 斜向擠出 | 公開 `linear_sweep` 斜向 → 體積 0、非流形 | 正交仍走 `linear_sweep`；斜向走 `non_manifold_linear_sweep` | 2×2×3、方向 (1,0,1) 體積 ≈ 8.4853、流形 |
| 倒圓 | `fillet_edges(b, edges_of_a)` 改寫 a | 只接受 `edge.brep()` 屬於目標的邊；有 OCP 時走 OCCT 以利辨識刪圓 | 自件垂直邊 r=1：體積 ≈ 991.4、流形 |
| 倒角 | （對標 `chamferFeatures`） | `chamfer_own_edges`／`chamfer_by_ids`：usd `fillet_edges(xsect_type=0)` 或 OCCT `MakeChamfer` | 自件垂直邊 d=1：體積 ≈ 980、流形 |
| 去掉倒圓 | `remove_fillet` 回成功、面數／體積不變 | **不暴露**該 API。能辨識的定半徑圓柱／球／環面倒圓用 OCCT Defeaturing 刪；找不到或沒改到幾何就 raise。`replay_unfillet` 仍是有副本時的保證路徑 | 盒：6 面、體積 1000；孔不被當成倒圓 |
| 平面切割 | usd `cut` 常回體積 0 | 失敗則 OCCT Splitter（先原語／面重建轉 OCCT） | 盒 x=5 切割體積 500 |

入口：`scripts/phase0/safe.py`。`scripts/phase0/harness.py` 預設跑全部腳本基本操作。每個破壞性呼叫後仍查流形與體積；布林前 `copy()`。

usd-brep 在 Linux／Windows 且操作正確時仍是預設核（`==1.0.0`）。**核修不了的操作改走 OCCT（OCP），能轉回則交回顯示。** usd `write_to_file` 是 SMLib 原生格式，不是 OCCT `.brep`；有 OCP 時布林／倒圓／抽殼／官方對稱件優先 OCCT。

**包裝解鎖的（已測綠，且在 viewport 可操作）：** 盒、斜向擠出、無約束封閉輪廓擠出、旋轉、簡單掃掠、布林、真 Mirror、倒圓（可點邊）、**倒角（可點邊）**、抽殼、平面切割（可點面）、平移、Press/Pull、辨識刪倒圓、副本重播撤倒圓、工作平面／軸／點、面／邊選取、第 2 期指令 DAG、第 3 期草圖約束、第 5 期開鏈關節驅動（含 **Pin-Slot／Planar**）。  
**仍然沒有的：** Fusion 式完整特徵樹、閉環機構、接觸／碰撞、PhysX、FEA、USD 存檔 UI、放樣／孔精靈／陣列、SURFACE／MESH 工作流、CAM／工程圖／協作／模擬／渲染／電子。viewport **沒有** `remove_fillet` 按鈕。

---

## 2. Fusion Design 建模對照表

範圍仍是 Design 工作區建模，不是整個 Fusion。細部組成見 [`fusion-design-composition.md`](fusion-design-composition.md)。

| Fusion Design 能力 | Fusion 裡是什麼 | 我們現在（腳本層） | 狀態 |
|---|---|---|---|
| **草圖** | 平面上畫線／圓／弧／矩形／樣條，投影邊、封閉輪廓 | 工作平面上線／圓；封閉輪廓擠出／旋轉。尚無樣條／投影邊 | 第 3 期已接子集 |
| **約束** | 幾何＋尺寸＋變數 | 重合、水平／垂直、平行、相切、線性／徑向 | 第 3 期已接這批 |
| **時間軸** | 特徵可回頭編輯、失敗可停在該步 | 草圖是重播節點，列表叫**時間軸** | 已穩 |
| **原語／擠出／旋轉／掃掠／布林／鏡像** | SOLID Create／Modify | 包裝＋斷言 | 已接 |
| **倒圓／倒角** | Fillet／Chamfer Features | 自件邊 fillet **與 chamfer** | **倒角已接** |
| **Remove fillet** | 拿掉倒圓 | 不暴露裸 API；辨識刪或 replay | 維持 |
| **抽殼／直接編輯／工作特徵** | Shell／Press Pull／Construct | 已接 | 已接 |
| **組裝／關節** | 七種 Joint、Drive Joint | 開鏈七種皆可作者；Pin-Slot／Planar 可 Drive | **七種齊** |
| **CAM／工程圖／…** | 別的工作區 | **排除** | 不進路線圖 |

一句話：第 1–5 期＋倒角＋Pin-Slot／Planar 已在 viewport。這**不是**完整 Fusion Design。

---

## 3. 下一步

1. 保持 `usd-brep==1.0.0`，單執行緒，固體只經 `scripts/phase0/safe.py`。草圖只經 `scripts/phase3/solver.py`。關節只經 `scripts/phase5/joints.py`。  
2. **UI 閘：畫面固體只准呼叫包裝 API，且 `harness.py` 維持綠。**  
3. 不要開 Fusion 式完整特徵樹。不要加 `remove_fillet` 按鈕。  
4. 後期候補：放樣／孔／陣列、樣條／投影邊、閉環機構、接觸集——不是目前完成定義。

核若之後修好 #1／#3，包裝可以改回官方 API，但成功仍以流形／體積為準，不以 API 回碼為準。
