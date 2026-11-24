# 下一步計畫（Design-modeling v3）

**版本：** 3.0  
**日期：** 2026-11-24（Asia/Taipei）  
**Repo：** https://github.com/wenyen-hsu/3d_modeling_tool（private `main`；v2 polish `52b95c0` → v3 params）  
**對照：** [`fusion-design-composition.md`](fusion-design-composition.md)、[`usage.md`](../usage.md)、[`project-plan.md`](project-plan.md)  
**核：** 仍是 `usd-brep==1.0.0`。固體只經 `scripts/phase0/safe.py`。不換核、不向上游提 PR。

---

## 1. 已完成（到 v3 參數化加深為止）

| 區塊 | 狀態 |
|---|---|
| Phase 0–5 骨架（safe／viewer／history／sketch／work features／joints） | 完成 |
| SOLID：原語、擠出／旋轉／掃掠、布林、Mirror、Fillet、Chamfer、Shell、切割、Press/Pull | 完成 |
| SOLID：Loft、Hole、矩形／圓形 Pattern、Sweep 路徑變體 | 完成（v1／v2） |
| Sketch：弧／矩形／多邊形／建構幾何／等式變數 | 完成（v2 A） |
| **時間軸可編輯／語意選取／失敗停步** | 完成（v2 B） |
| **Session Save／Open**、Drive 序列 | 完成（v2 C） |
| **文件參數表／特徵運算式／草圖 DOF＋衝突約束** | 完成（v3 Option D） |
| Construct：工作平面／軸／點 | 完成 |
| Assemble：七種開鏈關節 + Drive（含序列） | 完成 |
| 閘門：`harness.py` 綠、`viewer.py --check` 綠 | 完成 |

**維持排除：** SURFACE／MESH／鈑金、CAM／工程圖、完整 Fusion 特徵樹 UI、閉環機構、接觸／PhysX／FEA、`remove_fillet` 按鈕、rollback 分支合併、完整 `.f3d`。

---

## 2. 建議的下一目標（擇一開單）

一次只開**一條**主線。建議順序：**G → E → F**（D 已完成）。

### 選項 D — 參數化加深 — **已完成（v3）**

| 交付項 | 狀態 |
|---|---|
| 使用者參數表 | 完成：viewer 參數面板列出／新增／改名／刪除；改值整條時間軸重播 |
| 特徵引用變數 | 完成：擠出距離、倒圓半徑、Pattern 數量、box 尺寸等可填 `d1*2` |
| 草圖約束狀態 | 完成：顯示剩餘 DOF；過約束時列出衝突約束 id（不靜默失敗） |

### 選項 E — 組裝加深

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

### 選項 G — 草圖編輯工具（建議下一優先）

| 交付項 | 完成標準 |
|---|---|
| Trim／Extend | 修剪、延伸線段與弧到交點 |
| Offset／草圖倒角圓 | 輪廓偏移；草圖角落倒圓 |
| 同心／相等約束、草圖鏡像 | 可解、可擠出；harness + `--check` 覆蓋 |

### 選項 A／B／C — **已完成（v2）**

---

## 3. 不變的工程約束

1. `usd-brep==1.0.0`，單執行緒；固體只經 `safe.py`；草圖只經 `phase3`；關節只經 `phase5`。  
2. UI 固體只准呼叫包裝 API；合入前 `harness.py` 與 `viewer.py --check` 必須綠。  
3. 工作樹：編輯用 `/tmp` worktree；push 後只留 `~/Documents/3d_modeling_tool`。  
4. 不開：完整特徵樹 UI、閉環、接觸、PhysX、FEA、SURFACE／MESH／鈑金／CAM／工程圖、完整 `.f3d`。

---

## 4. 怎麼開下一輪

回覆要開的選項代號（建議 **G**）。開單後會建追蹤任務 + goal，並在 Mac 本機 `/tmp` worktree 實作、推 private `main`。
