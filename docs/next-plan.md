# 下一步計畫（Design-modeling v3）

**版本：** 3.1  
**日期：** 2026-11-24（Asia/Taipei）  
**Repo：** https://github.com/wenyen-hsu/3d_modeling_tool（private `main`；v3 params → sketch edit）  
**對照：** [`fusion-design-composition.md`](fusion-design-composition.md)、[`usage.md`](../usage.md)、[`project-plan.md`](project-plan.md)  
**核：** 仍是 `usd-brep==1.0.0`。固體只經 `scripts/phase0/safe.py`。不換核、不向上游提 PR。

---

## 1. 已完成（到 v3 草圖編輯為止）

| 區塊 | 狀態 |
|---|---|
| Phase 0–5 骨架（safe／viewer／history／sketch／work features／joints） | 完成 |
| SOLID：原語、擠出／旋轉／掃掠、布林、Mirror、Fillet、Chamfer、Shell、切割、Press/Pull、Loft／Hole／Pattern | 完成 |
| Sketch：弧／矩形／多邊形／建構／等式變數 | 完成（v2 A） |
| **時間軸可編輯／語意選取／失敗停步** | 完成（v2 B） |
| **Session Save／Open**、Drive 序列 | 完成（v2 C） |
| **文件參數表／特徵運算式／草圖 DOF＋衝突約束** | 完成（v3 D） |
| **Trim／Extend／Offset／草圖倒圓／同心／相等／草圖 Mirror** | 完成（v3 G） |
| Construct：工作平面／軸／點 | 完成 |
| Assemble：七種開鏈關節 + Drive（含序列） | 完成 |
| 閘門：`harness.py` 綠、`viewer.py --check` 綠 | 完成 |

**維持排除：** SURFACE／MESH／鈑金、CAM／工程圖、完整 Fusion 特徵樹 UI、閉環機構、接觸／PhysX／FEA、`remove_fillet` 按鈕、rollback 分支合併、完整 `.f3d`。

---

## 2. 建議的下一目標（擇一開單）

一次只開**一條**主線。建議順序：**E → F**（D、G 已完成）。

### 選項 D — 參數化加深 — **已完成（v3）**

### 選項 G — 草圖編輯工具 — **已完成（v3）**

| 交付項 | 狀態 |
|---|---|
| Trim／Extend | 完成：線段修剪／延伸至交點；harness + `--check` |
| Offset／草圖倒圓 | 完成：封閉輪廓偏移；共用角點倒圓弧 |
| 同心／相等約束、草圖鏡像 | 完成：可解、可擠出；軸上點焊接使半邊閉合 |

### 選項 E — 組裝加深（建議下一優先）

| 交付項 | 完成標準 |
|---|---|
| 多元件 | 時間軸中建立多個元件（各自歷史），再以關節組合 |
| 關節限制 | Revolute／Slider 等可設上下限；Drive 超限即停 |
| Motion link | 兩關節依比例連動（如齒輪比）；仍開鏈、無接觸 |

### 選項 F — 匯出／互通

| 交付項 | 完成標準 |
|---|---|
| STEP／STL 匯出 | 經 OCCT 匯出目前實體；重新讀回體積一致 |
| USD 場景匯出 | 匯出含 UsdPhysics 關節的 stage，可在 usdview 開啟 |

### 選項 A／B／C — **已完成（v2）**

---

## 3. 不變的工程約束

1. `usd-brep==1.0.0`，單執行緒；固體只經 `safe.py`；草圖只經 `phase3`；關節只經 `phase5`。  
2. UI 固體只准呼叫包裝 API；合入前 `harness.py` 與 `viewer.py --check` 必須綠。  
3. 工作樹：編輯用 `/tmp` worktree；push 後只留 `~/Documents/3d_modeling_tool`。  
4. 不開：完整特徵樹 UI、閉環、接觸、PhysX、FEA、SURFACE／MESH／鈑金／CAM／工程圖、完整 `.f3d`。

---

## 4. 怎麼開下一輪

回覆要開的選項代號（建議 **E**）。開單後會建追蹤任務 + goal，並在 Mac 本機 `/tmp` worktree 實作、推 private `main`。
