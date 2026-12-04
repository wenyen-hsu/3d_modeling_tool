# Owner 下一步計畫（Design-modeling v3 — historical snapshot）

**版本：** 3.4  
**日期：** 2026-11-24（Asia/Taipei）  
**Owner report date:** 2026-11-24 (Asia/Taipei); repository state/branch and completion claims are historical.
**對照：** [`fusion-design-composition.md`](fusion-design-composition.md)、[`usage.md`](../usage.md)、[`project-plan.md`](project-plan.md)、[`v3-test-report.md`](v3-test-report.md)  
**核：** 仍是 `usd-brep==1.0.0`。固體只經 `scripts/phase0/safe.py`。不換核、不向上游提 PR。

> **Historical owner provenance, not current acceptance.** The v3 plan, status tables, exclusions, and manual-test claims below describe the owner's dated 2026-11-24 work only. They do not define current product scope or prove this reconciliation candidate passed its gate. Current documented capabilities are in [`usage.md`](../usage.md); current candidate checks must be read from the named test modules and their latest run output. [`v3-test-report.md`](v3-test-report.md) and its screenshots remain historical evidence.

---

## 1. 已完成（v3 全部）

| 區塊 | 狀態 |
|---|---|
| Phase 0–5 骨架（safe／viewer／history／sketch／work features／joints） | 完成 |
| SOLID：原語、擠出／旋轉／掃掠、布林、Mirror、Fillet、Chamfer、Shell、切割、Press/Pull、Loft／Hole／Pattern | 完成 |
| Sketch：弧／矩形／多邊形／建構／等式變數 | 完成（v2 A） |
| **時間軸可編輯／語意選取／失敗停步** | 完成（v2 B） |
| **Session Save／Open**、Drive 序列 | 完成（v2 C） |
| **文件參數表／特徵運算式／草圖 DOF＋衝突約束** | 完成（v3 D） |
| **Trim／Extend／Offset／草圖倒圓／同心／相等／草圖 Mirror** | 完成（v3 G） |
| **多元件／關節限制／Motion link** | 完成（v3 E） |
| **STEP／STL 匯出（OCCT 體積 round-trip）＋USD UsdPhysics** | 完成（v3 F） |
| Construct：工作平面／軸／點 | 完成 |
| Assemble：七種開鏈關節 + Drive（含序列） | 完成 |
| 閘門：`harness.py` 綠、`viewer.py --check` 綠 | 完成 |
| **Hands-on 重測（live viewer HTTP＋UI）** | 完成：見 [`v3-test-report.md`](v3-test-report.md) |

**Owner v3 scope at that date (not current exclusions):** SURFACE／MESH／鈑金、CAM／工程圖、完整 Fusion 特徵樹 UI、閉環機構、接觸／PhysX／FEA、`remove_fillet` 按鈕、rollback 分支合併、完整 `.f3d`。 Consult [`usage.md`](../usage.md) for current documented capabilities.

**Historical owner v3 report (2026-11-24):** the owner recorded local live-viewer checks for D／G／E／F and a fix for colorless assembly meshes. This is not current candidate acceptance; details and screenshot paths are preserved in [`v3-test-report.md`](v3-test-report.md).

---

## 2. v3 選項狀態

| 選項 | 狀態 |
|---|---|
| D — 參數化加深 | **已完成** |
| G — 草圖編輯工具 | **已完成** |
| E — 組裝加深 | **已完成** |
| F — 匯出／互通 | **已完成** |
| A／B／C（v2） | **已完成** |

### 選項 F — 匯出／互通 — **已完成（v3）**

| 交付項 | 狀態 |
|---|---|
| STEP／STL 匯出 | 完成：`safe.export_step`／`export_stl`／`export_roundtrip`；讀回體積一致 |
| USD 場景匯出 | 完成：`Assembly.export_usd` 含 UsdPhysics；`Usd.Stage.Open` 可重開 |

---

## 3. 不變的工程約束

1. `usd-brep==1.0.0`，單執行緒；固體只經 `safe.py`；草圖只經 `phase3`；關節只經 `phase5`。  
2. UI 固體只准呼叫包裝 API；合入前 `harness.py` 與 `viewer.py --check` 必須綠。  
3. 工作樹：編輯用 `/tmp` worktree；push 後只留 `~/Documents/3d_modeling_tool`。  
4. Owner v3 plan's historical exclusions (not current scope): complete feature-tree UI, closed-loop mechanisms, contact/PhysX/FEA, SURFACE/MESH/sheet metal/CAM/drawings, and full `.f3d`. See [`usage.md`](../usage.md) for current documented capabilities.

---

## 4. 之後若再開單

v3 主線已結束。若要新能力，另開計劃（例如 FEA／閉環／`.f3d` 仍維持排除，除非明確改範圍）。
