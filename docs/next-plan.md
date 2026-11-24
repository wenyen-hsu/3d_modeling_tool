# 下一步計畫（Design-modeling v3 — 完成）

**版本：** 3.4  
**日期：** 2026-11-24（Asia/Taipei）  
**Repo：** https://github.com/wenyen-hsu/3d_modeling_tool（private `main`；**v3 completed + tested**）  
**對照：** [`fusion-design-composition.md`](fusion-design-composition.md)、[`usage.md`](../usage.md)、[`project-plan.md`](project-plan.md)、[`v3-test-report.md`](v3-test-report.md)  
**核：** 仍是 `usd-brep==1.0.0`。固體只經 `scripts/phase0/safe.py`。不換核、不向上游提 PR。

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

**維持排除：** SURFACE／MESH／鈑金、CAM／工程圖、完整 Fusion 特徵樹 UI、閉環機構、接觸／PhysX／FEA、`remove_fillet` 按鈕、rollback 分支合併、完整 `.f3d`。

**v3 completed + tested：** 2026-11-24 對 D／G／E／F 完成筆記中每一條「What to test manually」在本機跑過 live `viewer.py`；發現並修復組裝網格無 vertex color 時 `paintSelection` 崩潰。細節與截圖路徑見 [`v3-test-report.md`](v3-test-report.md)。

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
4. 不開：完整特徵樹 UI、閉環、接觸、PhysX、FEA、SURFACE／MESH／鈑金／CAM／工程圖、完整 `.f3d`。

---

## 4. 之後若再開單

v3 主線已結束。若要新能力，另開計劃（例如 FEA／閉環／`.f3d` 仍維持排除，除非明確改範圍）。
