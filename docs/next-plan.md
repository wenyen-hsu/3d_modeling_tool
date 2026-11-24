# 下一步計畫（Design-modeling v1 之後）

**版本：** 2.1  
**日期：** 2026-11-24（Asia/Taipei）  
**Repo：** https://github.com/wenyen-hsu/3d_modeling_tool（private `main`；v1 起點 `61ef925`，v2 草圖加深見最新 main）  
**對照：** [`fusion-design-composition.md`](fusion-design-composition.md)、[`usage.md`](../usage.md)、[`project-plan.md`](project-plan.md)  
**核：** 仍是 `usd-brep==1.0.0`。固體只經 `scripts/phase0/safe.py`。不換核、不向上游提 PR。

---

## 1. 已完成（到 v2 草圖加深為止）

| 區塊 | 狀態 |
|---|---|
| Phase 0–5 骨架（safe／viewer／history／sketch／work features／joints） | 完成 |
| SOLID：原語、擠出／旋轉／掃掠、布林、Mirror、Fillet、Chamfer、Shell、切割、Press/Pull | 完成 |
| SOLID：Loft、Hole、矩形／圓形 Pattern | 完成（v1） |
| Sketch：線／圓、基本幾何＋尺寸約束、樣條、投影邊 | 完成（v1） |
| Sketch：**弧**／**矩形**／**多邊形**／**建構幾何**／**等式變數** | 完成（v2 Option A） |
| Construct：工作平面／軸／點 | 完成 |
| Assemble：七種開鏈關節 + Drive（含 Pin-Slot、Planar、Ball 3-DOF） | 完成 |
| 閘門：`harness.py` 綠、`viewer.py --check` 綠 | 完成 |

**維持排除：** SURFACE／MESH／鈑金、CAM／工程圖、完整 Fusion 特徵樹、閉環機構、接觸／PhysX／FEA、`remove_fillet` 按鈕。

---

## 2. 建議的下一目標（擇一開單）

一次只開**一條**主線；完成定義寫在下面「完成標準」。未選中的條目仍是候補，不自動開工。

### 選項 A — 草圖加深 — **已完成（v2）**

| 交付項 | 狀態 |
|---|---|
| 弧（Arc） | 完成：可約束、可擠出；harness + `--check` |
| 矩形／多邊形 | 完成：參數化、可約束、可擠出 |
| 建構幾何 | 完成：輔助線／圓／弧不進實體輪廓 |
| 等式變數 | 完成：`d2 = d1/2`；改變數後依賴擠出重播 |

**仍不做：** 完整參數表 UI、跨零件連結變數、曲面草圖。

### 選項 B — 時間軸可編輯（建議下一優先）

**為什麼：** 現在是指令 DAG 重播；還不能像 Fusion 那樣改舊特徵參數並穩定重找面／邊。

| 交付項 | 完成標準 |
|---|---|
| 編輯已提交特徵參數 | 時間軸點選 → 改距離／角度／半徑等 → 自該節點重播成功 |
| 選取穩定 | 重播後同一語意面／邊仍可被後續 fillet／chamfer／Press-Pull 命中（有回歸測） |
| 失敗停步 | 重播失敗停在該步，保留 last-good body（沿用現況並寫進 `--check`） |

**不做（本選項）：** Fusion 式完整特徵樹 UI、rollback 分支合併。

### 選項 C — 產品打磨（小切片）

任選組合，各自獨立可驗收：

| 交付項 | 完成標準 |
|---|---|
| Sweep 路徑變體 | 剖面＋路徑多案例 harness 綠 |
| USD／場景存檔入口 | viewer 可存／開目前 session（不含完整 `.f3d`） |
| Drive 體驗 | 多關節序列／簡單 motion study 列表（仍開鏈、無接觸） |

---

## 3. 不變的工程約束

1. `usd-brep==1.0.0`，單執行緒；固體只經 `safe.py`；草圖只經 `phase3`；關節只經 `phase5`。  
2. UI 固體只准呼叫包裝 API；合入前 `harness.py` 與 `viewer.py --check` 必須綠。  
3. 工作樹：編輯用 `/tmp` worktree；push 後只留 `~/Documents/3d_modeling_tool`。  
4. 不開：完整特徵樹、閉環、接觸、PhysX、FEA、SURFACE／MESH／鈑金／CAM／工程圖。

---

## 4. 怎麼開下一輪

回覆要開的選項代號（B／C，或 C 的子項）。開單後會建追蹤任務 + goal，並在 Mac 本機 worktree 實作、推 private `main`。
