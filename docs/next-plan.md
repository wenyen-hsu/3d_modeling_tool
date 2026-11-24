# 下一步計畫（Design-modeling v2 打磨之後）

**版本：** 2.3  
**日期：** 2026-11-24（Asia/Taipei）  
**Repo：** https://github.com/wenyen-hsu/3d_modeling_tool（private `main`；v1 `61ef925` → v2 sketch → timeline → polish）  
**對照：** [`fusion-design-composition.md`](fusion-design-composition.md)、[`usage.md`](../usage.md)、[`project-plan.md`](project-plan.md)  
**核：** 仍是 `usd-brep==1.0.0`。固體只經 `scripts/phase0/safe.py`。不換核、不向上游提 PR。

---

## 1. 已完成（到 v2 產品打磨為止）

| 區塊 | 狀態 |
|---|---|
| Phase 0–5 骨架（safe／viewer／history／sketch／work features／joints） | 完成 |
| SOLID：原語、擠出／旋轉／掃掠、布林、Mirror、Fillet、Chamfer、Shell、切割、Press/Pull | 完成 |
| SOLID：Loft、Hole、矩形／圓形 Pattern | 完成（v1） |
| SOLID：**Sweep 路徑變體**（L／U／straight／zigzag／round_elbow＋圓剖面） | 完成（v2 Option C） |
| Sketch：線／圓、基本幾何＋尺寸約束、樣條、投影邊 | 完成（v1） |
| Sketch：**弧**／**矩形**／**多邊形**／**建構幾何**／**等式變數** | 完成（v2 Option A） |
| **時間軸：改參數重播／語意選取穩定／失敗停步** | 完成（v2 Option B） |
| **Session Save／Open**（指令日誌 JSON，非 `.f3d`） | 完成（v2 Option C） |
| Construct：工作平面／軸／點 | 完成 |
| Assemble：七種開鏈關節 + Drive（含 Pin-Slot、Planar、Ball 3-DOF） | 完成 |
| Assemble：**多關節 Drive 序列／motion study `arm_reach`** | 完成（v2 Option C） |
| 閘門：`harness.py` 綠、`viewer.py --check` 綠 | 完成 |

**維持排除：** SURFACE／MESH／鈑金、CAM／工程圖、完整 Fusion 特徵樹 UI、閉環機構、接觸／PhysX／FEA、`remove_fillet` 按鈕、rollback 分支合併、完整 `.f3d`。

---

## 2. 建議的下一目標（擇一開單）

一次只開**一條**主線。A／B／C 均已完成；下一輪需新選項（例如更深的參數化、更多 motion studies、或文件／匯出切片），再開單前先對齊範圍。

### 選項 A — 草圖加深 — **已完成（v2）**

### 選項 B — 時間軸可編輯 — **已完成（v2）**

### 選項 C — 產品打磨 — **已完成（v2）**

| 交付項 | 狀態 |
|---|---|
| Sweep 路徑變體 | 完成：L／U／straight／zigzag／round_elbow＋circle；harness／`--check` 綠 |
| USD／場景存檔入口 | 完成：viewer Save／Open session JSON；重播經 `safe.py`；非 `.f3d` |
| Drive 體驗 | 完成：`drive_sequence`＋`MOTION_STUDIES.arm_reach`；Arm／Sequence 工具列；仍開鏈、無接觸 |

---

## 3. 不變的工程約束

1. `usd-brep==1.0.0`，單執行緒；固體只經 `safe.py`；草圖只經 `phase3`；關節只經 `phase5`。  
2. UI 固體只准呼叫包裝 API；合入前 `harness.py` 與 `viewer.py --check` 必須綠。  
3. 工作樹：編輯用 `/tmp` worktree；push 後只留 `~/Documents/3d_modeling_tool`。  
4. 不開：完整特徵樹 UI、閉環、接觸、PhysX、FEA、SURFACE／MESH／鈑金／CAM／工程圖、完整 `.f3d`。

---

## 4. 怎麼開下一輪

回覆要開的新主線代號與範圍。開單後會建追蹤任務 + goal，並在 Mac 本機 `/tmp` worktree 實作、推 private `main`。
