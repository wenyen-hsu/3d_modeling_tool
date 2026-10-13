# 下一步計畫（腳本層修好四個基本操作之後）

**版本：** 1.1  
**日期：** 2026-10-14  
**不矛盾：** [`project-plan.md`](project-plan.md)、[`fusion-modeling-scope.md`](fusion-modeling-scope.md)、[`phase-0-kernel-validation.md`](phase-0-kernel-validation.md)  
**核：** 仍是 usd-brep `==1.0.0`。不能向上游提 PR，也不換核。

---

## 1. 現在真實到哪裡

第 0 期驗證已完成：issue #1–#3 與 `remove_fillet` 假成功穩定重現，靜默錯不當通過。**第 1 期 MVP viewport 已開，且基本建模功能在產品裡可用（不只 harness）：** `scripts/phase1/viewer.py`，畫面只准呼叫 `scripts/phase0/safe.py`。**第 2 期應用層歷史已接上：** `scripts/phase2/history.py`，viewport 右側是可重播歷史列表（不叫時間軸）。

使用者要先把「基本操作」在腳本 API 做對。我們沒有改 NVIDIA 核，只改**我們的呼叫路徑**：

| 使用者要的操作 | 核的靜默錯 | 腳本 API 現在怎麼做 | 斷言 |
|---|---|---|---|
| 鏡像／對稱聯集 | `boolean_union(a, scale(a,(-1,1,1)))` 丟半邊、仍 `manifold=True` | **禁止**反射縮放。真 Mirror：OCCT `gp_Trsf.SetMirror` 過任意平面，再 fuse。`symmetric_union` 的 rotate180 仍可用 | 官方件體積 ≈ 3913.17，bbox 對平面對稱 |
| 斜向擠出 | 公開 `linear_sweep` 斜向 → 體積 0、非流形 | 正交仍走 `linear_sweep`；斜向走 `non_manifold_linear_sweep` | 2×2×3、方向 (1,0,1) 體積 ≈ 8.4853、流形 |
| 倒圓 | `fillet_edges(b, edges_of_a)` 改寫 a | 只接受 `edge.brep()` 屬於目標的邊 | 自件垂直邊 r=1：體積 ≈ 991.4、流形 |
| 去掉倒圓 | `remove_fillet` 回成功、面數／體積不變 | **不暴露**該 API。能辨識的定半徑圓柱／球／環面倒圓用 OCCT Defeaturing 刪；找不到或沒改到幾何就 raise。`replay_unfillet` 仍是有副本時的保證路徑 | 盒：6 面、體積 1000；孔不被當成倒圓 |

入口：`scripts/phase0/safe.py`。`scripts/phase0/harness.py` 預設跑全部第 1 期腳本基本操作。每個破壞性呼叫後仍查流形與體積；布林前 `copy()`。

usd-brep 在 Linux／Windows 且操作正確時仍是預設核（`==1.0.0`）。**核修不了的操作改走 OCCT（OCP），能轉回 `.brep` 再交 usd-brep。** 本機 macOS 沒有 usd-brep wheel，基本操作用 OCCT 過斷言。

**包裝解鎖的（已測綠，且在 viewport 可操作）：** 盒、斜向擠出、無約束封閉輪廓擠出、旋轉、簡單掃掠、布林、真 Mirror、倒圓（可點邊）、抽殼、平面切割（可點面）、平移、辨識刪倒圓、副本重播撤倒圓、世界／偏移／面工作平面、面／邊選取、第 2 期指令 DAG（節點 = 操作 + 參數 + 幾何選取查詢；改參數從根經 `safe.py` 重播；失敗會露出錯誤並保留上一版幾何）。  
**仍然沒有的：** 2D 約束 solver、Fusion 式可編輯特徵樹、關節、USD 存檔 UI、CAM／工程圖／協作／模擬／渲染／電子。viewport **沒有** `remove_fillet` 按鈕，歷史列表**不叫時間軸**。倒圓辨識不含倒角、變半徑、或「故意做成的缺角圓柱」。核 bug 還在；誰直接打裸 usd-brep API 仍會踩到。主核沒換成 OCCT。

---

## 2. Fusion Design 建模對照表

範圍仍是 Design 工作區建模，不是整個 Fusion。對照用終端使用者任務。

| Fusion Design 能力 | Fusion 裡是什麼 | 我們現在（腳本層） | 第 1 期 MVP 才准承諾 | 更後期 |
|---|---|---|---|---|
| **草圖** | 平面上畫線／圓／弧／矩形／樣條，投影邊、封閉輪廓 | 無約束封閉輪廓可擠出；**沒有** 2D solver | 不要承諾約束 | 第 3 期才接 2D solver |
| **約束** | 幾何＋尺寸＋變數；欠約束可拖、過約束可診斷 | **無** | **不要承諾** | 第 3 期整顆 solver |
| **時間軸** | 特徵可回頭編輯、失敗可停在該步 | 第 2 期 DAG：改參數從根重播；選取是幾何查詢。UI **不叫時間軸**，也還不是 Fusion 特徵樹 | 不要叫時間軸 | 第 3 期草圖接上後才像時間軸 |
| **原語** | 盒、柱… | 可用（`create_box`／`create_cylinder`…） | 同左，經斷言 | — |
| **擠出** | 輪廓沿方向長出固體，含斜向 | 正交：`linear_sweep`。斜向：**不**走公開 `linear_sweep`，改 `non_manifold_linear_sweep` | 只暴露包裝後的擠出 | — |
| **旋轉** | 輪廓繞軸 | 核 `rotational_sweep` 基線可用 | 包裝＋斷言 | — |
| **掃掠／放樣** | 沿路徑／多截面 | 簡單折線掃掠（直角轉角 pipe）已在 viewport | 只承諾簡單掃掠 | 複雜掃掠／放樣後期 |
| **布林** | 聯集／差／交 | 一般盒／柱布林可用；**反射縮放對稱聯集禁用**，改 rotate180 | 只經 `copy()`＋斷言的布林 | — |
| **鏡像／對稱** | Mirror 特徵 | 任意平面真 Mirror（OCCT SetMirror + 聯集）。usd-brep 反射縮放聯集仍禁用 | 包裝後的 `mirror`／`mirror_union` | — |
| **倒圓／倒角** | 選自己的邊 | 自件邊可用；跨件邊**拒絕** | 選取必須屬於當前零件 | — |
| **Remove fillet** | 拿掉倒圓回到歷史 | 核 API 說謊，**不暴露**。定半徑倒圓可辨識刪；否則 `replay_unfillet`。改參數也可從根重播 | 不要把裸 `remove_fillet` 做成按鈕 | — |
| **抽殼** | 向內／向外 | 基線可用（正距離向外） | 包裝＋斷言 | — |
| **直接編輯** | Press/Pull、移面 | 只有破壞性變換／切割 | 最少移面／切平面 | 識別式 Push/Pull 後期 |
| **工作特徵** | 建構平面／軸／點 | 世界 XY／XZ／YZ＋從面／平面偏移 | 同左 | 第 4 期齊全 |
| **選取持久化** | 重播後仍是「那條邊」 | 存幾何查詢（近點／法向），重播時對當前鑲嵌最近面／邊；不存指標、不存 USD index | 不要存 USD index | 第 3 期再強化 |
| **顯示／檔案** | 著色＋邊、存 .f3d | 單零件 viewport：鑲嵌著色＋B-Rep 邊＋選取；尚無存檔 UI | 只經包裝 API | omniSolid 存檔後期 |
| **組裝／關節** | 七種 Joint、Drive Joint | **無** | **無（不進 MVP）** | 第 5 期 UsdPhysics＋Pinocchio FK，非 PhysX／接觸／FEA |
| **CAM／工程圖／協作／模擬／渲染／電子** | 別的工作區 | **排除** | **排除** | 不進路線圖 |

一句話：第 1 期基本建模已在 viewport 可操作，第 2 期可改參數從根重播。這**不是** Fusion Design。

---

## 3. 下一步（歷史已開，閘仍在）

1. 保持 `usd-brep==1.0.0`，單執行緒，只經 `scripts/phase0/safe.py`。改參數只准從根重播，不准就地改核指標。  
2. **UI 閘：畫面只准呼叫包裝 API，且 `harness.py` 維持綠。** 不要在畫面裡接裸 usd-brep 或 lying API。失敗重播必須露出錯誤。  
3. 不要開 2D 約束 solver、Fusion 式特徵樹、關節。不要加 `remove_fillet` 按鈕。歷史列表不要改名叫時間軸。

核若之後修好 #1／#3，包裝可以改回官方 API，但成功仍以流形／體積為準，不以 API 回碼為準。
