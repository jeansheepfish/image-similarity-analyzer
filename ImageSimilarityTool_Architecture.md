# 图片相似度对比自动分析工具 — 架构设计文档

| 文档编号 | IST-ARCH-2026-001 |
|---------|-------------------|
| 版本 | v1.0 |
| 作者 | 系统架构师 |
| 日期 | 2026-06-10 |

---

## 1. 架构概览

```
┌─────────────────────────────────────────────────────┐
│                    GUI 层 (tkinter/ttk)               │
│  ┌──────────┐ ┌──────────┐ ┌──────────────────────┐ │
│  │ 控制面板  │ │ 相似列表  │ │     图片预览面板       │ │
│  │(阈值/按钮)│ │(Treeview)│ │ (双画布+操作按钮)      │ │
│  └──────────┘ └──────────┘ └──────────────────────┘ │
├─────────────────────────────────────────────────────┤
│                 业务逻辑层 (Controller)               │
│  ┌──────────────┐ ┌─────────────┐ ┌──────────────┐ │
│  │ ScanManager  │ │AnalyzeEngine│ │ ResultExport │ │
│  │  目录扫描     │ │  分析调度    │ │  结果导出     │ │
│  └──────────────┘ └─────────────┘ └──────────────┘ │
├─────────────────────────────────────────────────────┤
│                  算法层 (Algorithm)                   │
│  ┌──────────┐ ┌──────────┐ ┌──────────┐ ┌────────┐ │
│  │ pHash    │ │Histogram │ │  SSIM    │ │Scorer  │ │
│  │Engine    │ │ Engine   │ │ Engine   │ │ 加权评分│ │
│  └──────────┘ └──────────┘ └──────────┘ └────────┘ │
├─────────────────────────────────────────────────────┤
│                   数据层 (Data)                       │
│  ┌──────────────┐ ┌─────────────┐ ┌──────────────┐ │
│  │ ImageLoader  │ │TimeIndexer  │ │ ResultCache  │ │
│  │ PIL/OpenCV   │ │ 时序索引     │ │  结果缓存     │ │
│  └──────────────┘ └─────────────┘ └──────────────┘ │
└─────────────────────────────────────────────────────┘
```

### 1.1 分层职责

| 层 | 职责 | 依赖 |
|---|------|------|
| GUI 层 | 用户交互、数据展示、事件响应 | 业务逻辑层 |
| 业务逻辑层 | 流程编排、线程管理、结果聚合 | 算法层 + 数据层 |
| 算法层 | 图像特征提取、相似度计算 | 数据层（图像加载） |
| 数据层 | 文件 I/O、图像解码、时序解析 | 无（底层库） |

---

## 2. 技术选型

| 组件 | 选型 | 版本 | 理由 |
|------|------|------|------|
| GUI 框架 | tkinter / ttk | Python 内置 | 零依赖、Windows 原生风格、足够轻量 |
| 图像加载 | Pillow (PIL) | ≥9.0 | 支持多格式、缩略图生成、内存友好 |
| 图像处理 | OpenCV (cv2) | ≥4.5 | SSIM 计算、直方图、高效的 NumPy 矩阵运算 |
| 感知哈希 | imagehash | ≥4.3 | 成熟的 pHash/dHash/aHash 实现 |
| 数值计算 | NumPy | ≥1.20 | OpenCV 依赖，矩阵运算 |
| 线程 | threading | Python 内置 | 后台分析不阻塞 UI |
| CSV 导出 | csv | Python 内置 | 轻量导出，Excel 兼容 |

### 2.1 不引入的技术及理由

| 未选技术 | 理由 |
|---------|------|
| PyQt/PySide | 额外 50MB+ 依赖，安装复杂，对单文件工具过重 |
| SQLite | 本次数据量小（最多数千条记录），内存数据结构足够 |
| asyncio | 计算密集型任务不需要异步 I/O，多线程更合适 |
| multiprocessing | 单机分析任务用线程足够，多进程增加复杂度 |

---

## 3. 模块设计

### 3.1 模块划分

```
image_similarity_tool.py  (单文件，~800行)
│
├── class TimeIndexer          数据层 — 时序索引
│   - parse_filename_time()    从文件名提取时间戳
│   - build_index()            建立排序索引
│   - get_window_neighbors()   获取窗口内邻居索引
│
├── class ImageLoader          数据层 — 图像加载
│   - load_image()             加载并转 RGB
│   - load_thumbnail()         加载缩略图
│   - get_supported_files()    扫描目录获取支持格式
│
├── class PHashEngine          算法层 — 感知哈希
│   - compute()                计算 pHash
│   - compare()                比较两个哈希
│
├── class HistogramEngine      算法层 — 直方图
│   - compute()                计算 HSV 直方图
│   - compare()                直方图相关性
│
├── class SSIMEngine           算法层 — SSIM
│   - compute()                计算 SSIM 结构相似度
│   - compare()                (在 compute 内完成)
│
├── class SimilarityScorer     算法层 — 综合评分
│   - score_pair()             加权综合评分
│   - WEIGHTS = (0.35, 0.30, 0.35)
│
├── class AnalyzeEngine        业务逻辑层 — 分析引擎
│   - run_full_comparison()    全量 O(n²) 比对
│   - run_windowed_comparison() 滑动窗口 O(n×w) 比对
│   - analyze_directory()      主入口，调度两种模式
│
├── class ResultManager        业务逻辑层 — 结果管理
│   - filter_by_threshold()    阈值过滤
│   - sort_by_similarity()     按相似度排序
│   - export_csv()             导出 CSV
│
└── class Application(tk.Tk)   GUI 层 — 主应用
    ├── ControlPanel            控制面板 (目录、阈值、按钮)
    ├── ProgressBar             进度条
    ├── SimilarityTreeView      相似组列表
    ├── ImagePreviewPanel       图片预览面板
    └── StatusBar               状态栏
```

### 3.2 核心类图

```
┌─────────────┐     ┌──────────────┐
│ Application │────>│AnalyzeEngine │
│   (tk.Tk)   │     │ (Thread)     │
└─────────────┘     └──────┬───────┘
                           │ uses
              ┌────────────┼────────────┐
              ▼            ▼            ▼
     ┌──────────┐ ┌──────────────┐ ┌────────────┐
     │ImageLoader│ │SimilarityScorer│ │ResultManager│
     └──────────┘ └──────┬───────┘ └────────────┘
                         │ composes
           ┌─────────────┼─────────────┐
           ▼             ▼             ▼
    ┌──────────┐ ┌──────────────┐ ┌──────────┐
    │PHashEngine│ │HistogramEngine│ │SSIMEngine│
    └──────────┘ └──────────────┘ └──────────┘
```

---

## 4. 关键接口定义

### 4.1 SimilarityScorer.score_pair()

```python
def score_pair(img_a: np.ndarray, img_b: np.ndarray) -> dict:
    """
    对两张图片计算综合相似度。

    Args:
        img_a: 图片 A 的 NumPy 数组 (H, W, 3), RGB
        img_b: 图片 B 的 NumPy 数组 (H, W, 3), RGB

    Returns:
        {
            "composite": float,  # 0-100, 综合加权得分
            "phash": float,      # 0-100, 感知哈希分项
            "histogram": float,  # 0-100, 直方图分项
            "ssim": float,       # 0-100, SSIM 分项
        }
    """
```

### 4.2 AnalyzeEngine.analyze_directory()

```python
def analyze_directory(
    self,
    directory: str,
    threshold: float,
    window_size: int = 5,
    progress_callback: Callable[[int, int], None] = None,
    result_callback: Callable[[list], None] = None,
) -> list:
    """
    分析目录下所有图片的相似度。

    Args:
        directory: 图片目录路径
        threshold: 相似度阈值 (0-100)
        window_size: 滑动窗口半径 (默认±5)
        progress_callback: 进度回调 (current, total)
        result_callback: 结果回调 (similar_groups)

    Returns:
        [
            {
                "file_a": str,       # 图片A路径
                "file_b": str,       # 图片B路径
                "composite": float,  # 综合相似度
                "phash": float,
                "histogram": float,
                "ssim": float,
                "index_a": int,      # 时序索引A
                "index_b": int,      # 时序索引B
            },
            ...
        ]
    """
```

### 4.3 TimeIndexer 核心方法

```python
class TimeIndexer:
    def parse_filename_time(self, filename: str) -> Optional[datetime]:
        """从 '2026-06-09_06-30-05.png' 格式文件名提取时间"""

    def get_window_neighbors(self, index: int, window_size: int, total: int) -> list:
        """获取 index 附近的窗口邻居索引列表，不越界"""
```

---

## 5. 数据流设计

### 5.1 分析流程数据流

```
Start
 │
 ├─ 1. ImageLoader.get_supported_files(directory)
 │     → List[Path] (sorted by filename)
 │
 ├─ 2. TimeIndexer.build_index(file_list)
 │     → List[(Path, datetime, index)]
 │
 ├─ 3. AnalyzeEngine._preload_images(file_list)
 │     → List[(Path, np.ndarray)]  (全部预加载到内存)
 │
 ├─ 4. 滑动窗口比对循环:
 │     for i, (path_i, img_i) in enumerate(images):
 │         neighbors = TimeIndexer.get_window_neighbors(i, 5, total)
 │         for j in neighbors where j > i:
 │             score = Scorer.score_pair(img_i, img_j)
 │             if score["composite"] >= threshold:
 │                 results.append(group)
 │         progress_callback(i+1, total)
 │
 ├─ 5. ResultManager.sort_by_similarity(results)
 │     → results sorted by composite desc
 │
 └─ 6. result_callback(results)  → GUI 更新
```

### 5.2 时序优化：滑动窗口策略

全量比对：111 张 → C(111,2) = 6105 次比对

滑动窗口（w=5）：
- 每张图片与前后各 5 张比对 → 每张约 10 次
- 合计约 111×5 = 555 次窗口内比对（j>i 约束）
- 额外抽样跨窗口比对（每 10 张选 1 对跨窗口）→ ~50 次
- 总计约 600 次，降低约 90%

```
图片索引:  [0] [1] [2] [3] [4] [5] [6] [7] [8] [9] [10] ...
窗口示例:  |←── index=5 的滑动窗口(w=5) ──→|
          与 0,1,2,3,4,6,7,8,9,10 比对

跨窗口防漏:  每隔 skip 张图片额外比对一对距离 > w 的图片
```

---

## 6. 性能优化策略

### 6.1 时序优化（滑动窗口）

- **核心优化**：将 O(n²) 降为 O(n×w)
- **窗口大小**：默认 w=5（前后各 5 张，共 10 个邻居）
- **防遗漏机制**：每隔 ceil(n/20) 张图片随机抽取 1 对跨窗口图片进行全量比对
- **自适应窗口**：当 n < 20 时自动切换为全量比对（小数据集优化无意义）

### 6.2 图像预加载

- 一次性将所有图片加载到内存（111 张 × ~1MB = ~111MB，在 512MB 预算内）
- 避免重复磁盘 I/O
- 使用 PIL 的缩略图模式减少预览内存占用

### 6.3 图像尺寸统一

- SSIM 要求两张图片尺寸一致
- 将图片统一 resize 到 256×256 后再做特征提取
- 平衡精度与性能

### 6.4 哈希缓存

- pHash 只在首次计算时执行，结果缓存到字典
- 每张图片计算一次，后续比对直接复用

---

## 7. 错误处理策略

| 错误类型 | 处理策略 | 用户提示 |
|---------|---------|---------|
| 目录不存在 | 弹出警告框，分析中止 | "所选目录不存在，请重新选择" |
| 目录无图片 | 弹出提示框，分析中止 | "所选目录中未找到支持的图片文件" |
| 图片读取失败 | 跳过该文件，继续处理其他 | 在状态栏显示计数 "跳过 X 张无法读取" |
| 图片尺寸异常 | 自动 resize 到 256×256 | 静默处理 |
| 内存不足 | 捕获 MemoryError，提示用户 | "内存不足，请关闭其他应用后重试" |
| OpenCV 错误 | 降级处理（跳过 SSIM，降至双引擎） | "SSIM 计算异常，已降级为双引擎模式" |
| 线程异常 | 捕获后通过回调通知 GUI | 弹窗显示具体错误信息 |

---

## 8. GUI 线程安全设计

```
┌─────────────────┐     queue.Queue     ┌─────────────────┐
│   Worker Thread  │ ──────────────────> │   Main Thread    │
│  (AnalyzeEngine) │   (progress,       │  (tkinter GUI)   │
│                  │    result_batch)    │                  │
└─────────────────┘                     └─────────────────┘

- 工作线程通过 after() 定时检查队列
- 进度更新：每完成一张，放入进度元组 (current, total)
- 结果更新：每发现一组相似，放入结果字典
- 主线程每 100ms 轮询队列，批量更新 UI
```

---

## 9. 文件结构

```
output/
├── ImageSimilarityTool_PRD.md            # PRD 文档
├── ImageSimilarityTool_Architecture.md   # 架构设计文档
├── image_similarity_tool.py             # 完整源代码（单文件）
└── ImageSimilarityTool_TestReport.md     # 测试报告
```