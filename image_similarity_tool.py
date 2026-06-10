#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
图片相似度对比自动分析工具
Windows 单文件可运行工具，支持时序优化
技术栈：Python 3.8+ + tkinter + Pillow + OpenCV + imagehash
"""

import os
import sys
import shutil
import traceback
import time
import threading
import queue
import csv
from datetime import datetime
from pathlib import Path
from typing import List, Tuple, Dict, Optional, Any, Callable
from tkinter import *
from tkinter import ttk, filedialog, messagebox
from tkinter.font import Font
import tkinter as tk

# 第三方库
import numpy as np
from PIL import Image, ImageTk
import cv2
import imagehash

# ============================================================================
# 1. 数据层 - 时序索引
# ============================================================================

class TimeIndexer:
    """从文件名提取时间信息，建立时序索引"""
    
    @staticmethod
    def parse_filename_time(filename: str) -> Optional[datetime]:
        """
        从 '2026-06-09_06-30-05.png' 格式文件名提取时间
        支持多种常见命名格式
        """
        try:
            # 格式1: YYYY-MM-DD_HH-MM-SS
            if '_' in filename and '-' in filename:
                base = filename.split('.')[0]  # 去掉扩展名
                date_part, time_part = base.split('_')
                year, month, day = map(int, date_part.split('-'))
                hour, minute, second = map(int, time_part.split('-'))
                return datetime(year, month, day, hour, minute, second)
            
            # 格式2: YYYYMMDD_HHMMSS
            if '_' in filename and len(filename) >= 15:
                base = filename.split('.')[0]
                if len(base) == 15 and base[8] == '_':
                    date_str = base[:8]
                    time_str = base[9:]
                    year, month, day = int(date_str[:4]), int(date_str[4:6]), int(date_str[6:8])
                    hour, minute, second = int(time_str[:2]), int(time_str[2:4]), int(time_str[4:6])
                    return datetime(year, month, day, hour, minute, second)
        except Exception:
            pass
        return None
    
    @staticmethod
    def get_window_neighbors(index: int, window_size: int, total: int) -> List[int]:
        """
        获取 index 附近的滑动窗口邻居索引列表
        只返回 index 之后的邻居（避免重复比对）
        
        Args:
            index: 当前图片索引
            window_size: 窗口半径（前后各 window_size 张）
            total: 总图片数
            
        Returns:
            邻居索引列表
        """
        start = max(0, index - window_size)
        end = min(total - 1, index + window_size)
        neighbors = []
        for j in range(start, end + 1):
            if j > index:  # 只比对后面的图片，避免重复
                neighbors.append(j)
        return neighbors

# ============================================================================
# 2. 数据层 - 图像加载
# ============================================================================

class ImageLoader:
    """图片加载与预处理"""
    
    SUPPORTED_EXTS = {'.png', '.jpg', '.jpeg', '.bmp', '.gif', '.webp', '.tiff', '.tif'}
    
    @staticmethod
    def get_supported_files(directory: str) -> List[Path]:
        """扫描目录获取所有支持的图片文件，按文件名排序"""
        if not os.path.isdir(directory):
            return []
        
        # 使用 set 去重，避免 Windows 大小写不敏感导致同一文件被匹配两次
        files_set = set()
        for ext in ImageLoader.SUPPORTED_EXTS:
            for f in Path(directory).glob(f'*{ext}'):
                files_set.add(f.resolve())
        
        # 按文件名排序（时序命名）
        files = sorted(files_set, key=lambda x: x.name)
        return files
    
    @staticmethod
    def load_image(filepath: Path, target_size: Tuple[int, int] = (256, 256)) -> Optional[np.ndarray]:
        """加载图片并转换为统一尺寸的 RGB NumPy 数组"""
        try:
            with Image.open(filepath) as img:
                img = img.convert('RGB')
                img = img.resize(target_size, Image.Resampling.LANCZOS)
                return np.array(img)
        except Exception:
            return None
    
    @staticmethod
    def load_thumbnail(filepath: Path, max_size: Tuple[int, int] = (300, 200)) -> Optional[ImageTk.PhotoImage]:
        """加载缩略图用于 GUI 预览"""
        try:
            with Image.open(filepath) as img:
                img.thumbnail(max_size, Image.Resampling.LANCZOS)
                return ImageTk.PhotoImage(img)
        except Exception:
            return None

# ============================================================================
# 3. 算法层 - 三引擎相似度计算
# ============================================================================

class PHashEngine:
    """感知哈希相似度引擎"""
    
    @staticmethod
    def compute(img: np.ndarray) -> Optional[imagehash.ImageHash]:
        """计算图片的感知哈希"""
        try:
            pil_img = Image.fromarray(img)
            return imagehash.phash(pil_img)
        except Exception:
            return None
    
    @staticmethod
    def compare(hash_a: imagehash.ImageHash, hash_b: imagehash.ImageHash) -> float:
        """比较两个哈希，返回相似度百分比 (0-100)"""
        if hash_a is None or hash_b is None:
            return 0.0
        # 汉明距离转相似度
        hamming = hash_a - hash_b
        max_hamming = 64  # pHash 是 64 位
        similarity = max(0.0, 100.0 * (1.0 - hamming / max_hamming))
        return similarity

class HistogramEngine:
    """直方图相似度引擎"""
    
    @staticmethod
    def compute(img: np.ndarray) -> Optional[np.ndarray]:
        """计算 HSV 直方图"""
        try:
            hsv = cv2.cvtColor(img, cv2.COLOR_RGB2HSV)
            # 计算 3D 直方图 (H: 8 bins, S: 8 bins, V: 4 bins)
            hist = cv2.calcHist([hsv], [0, 1, 2], None, [8, 8, 4], [0, 180, 0, 256, 0, 256])
            cv2.normalize(hist, hist, alpha=0, beta=1, norm_type=cv2.NORM_MINMAX)
            return hist
        except Exception:
            return None
    
    @staticmethod
    def compare(hist_a: np.ndarray, hist_b: np.ndarray) -> float:
        """使用巴氏距离比较直方图，返回相似度百分比"""
        if hist_a is None or hist_b is None:
            return 0.0
        try:
            # 巴氏距离转相似度
            bhattacharyya = cv2.compareHist(hist_a, hist_b, cv2.HISTCMP_BHATTACHARYYA)
            similarity = max(0.0, 100.0 * (1.0 - bhattacharyya))
            return similarity
        except Exception:
            return 0.0

class SSIMEngine:
    """结构相似度引擎"""
    
    @staticmethod
    def compute(img_a: np.ndarray, img_b: np.ndarray) -> float:
        """计算 SSIM 结构相似度，返回百分比 (0-100)"""
        try:
            # 转换为灰度
            gray_a = cv2.cvtColor(img_a, cv2.COLOR_RGB2GRAY)
            gray_b = cv2.cvtColor(img_b, cv2.COLOR_RGB2GRAY)
            
            # 计算 SSIM
            C1 = (0.01 * 255) ** 2
            C2 = (0.03 * 255) ** 2
            
            mu_a = cv2.GaussianBlur(gray_a, (11, 11), 1.5)
            mu_b = cv2.GaussianBlur(gray_b, (11, 11), 1.5)
            
            mu_a_sq = mu_a ** 2
            mu_b_sq = mu_b ** 2
            mu_ab = mu_a * mu_b
            
            sigma_a_sq = cv2.GaussianBlur(gray_a ** 2, (11, 11), 1.5) - mu_a_sq
            sigma_b_sq = cv2.GaussianBlur(gray_b ** 2, (11, 11), 1.5) - mu_b_sq
            sigma_ab = cv2.GaussianBlur(gray_a * gray_b, (11, 11), 1.5) - mu_ab
            
            ssim_map = ((2 * mu_ab + C1) * (2 * sigma_ab + C2)) / ((mu_a_sq + mu_b_sq + C1) * (sigma_a_sq + sigma_b_sq + C2))
            
            # 返回平均 SSIM 值
            ssim = np.mean(ssim_map)
            return max(0.0, 100.0 * ssim)
        except Exception:
            return 0.0

# ============================================================================
# 4. 算法层 - 综合评分器
# ============================================================================

class SimilarityScorer:
    """加权综合评分器"""
    
    # 权重配置：pHash(35%) + 直方图(30%) + SSIM(35%)
    WEIGHTS = {
        'phash': 0.35,
        'histogram': 0.30,
        'ssim': 0.35
    }
    
    def __init__(self):
        self.phash_cache = {}  # 文件路径 -> pHash
        self.hist_cache = {}   # 文件路径 -> 直方图
    
    def score_pair(self, file_a: str, img_a: np.ndarray, file_b: str, img_b: np.ndarray) -> Dict[str, float]:
        """
        对两张图片进行综合相似度评分
        
        Returns:
            {
                'composite': 综合相似度 (0-100),
                'phash': pHash 相似度 (0-100),
                'histogram': 直方图相似度 (0-100),
                'ssim': SSIM 相似度 (0-100)
            }
        """
        # 1. 计算 pHash（缓存）
        if file_a not in self.phash_cache:
            self.phash_cache[file_a] = PHashEngine.compute(img_a)
        if file_b not in self.phash_cache:
            self.phash_cache[file_b] = PHashEngine.compute(img_b)
        
        phash_score = PHashEngine.compare(self.phash_cache[file_a], self.phash_cache[file_b])
        
        # 2. 计算直方图（缓存）
        if file_a not in self.hist_cache:
            self.hist_cache[file_a] = HistogramEngine.compute(img_a)
        if file_b not in self.hist_cache:
            self.hist_cache[file_b] = HistogramEngine.compute(img_b)
        
        hist_score = HistogramEngine.compare(self.hist_cache[file_a], self.hist_cache[file_b])
        
        # 3. 计算 SSIM（无缓存）
        ssim_score = SSIMEngine.compute(img_a, img_b)
        
        # 4. 加权综合
        composite = (
            phash_score * self.WEIGHTS['phash'] +
            hist_score * self.WEIGHTS['histogram'] +
            ssim_score * self.WEIGHTS['ssim']
        )
        
        return {
            'composite': round(composite, 2),
            'phash': round(phash_score, 2),
            'histogram': round(hist_score, 2),
            'ssim': round(ssim_score, 2)
        }

# ============================================================================
# 5. 业务逻辑层 - 分析引擎
# ============================================================================

class AnalyzeEngine:
    """核心分析引擎，支持滑动窗口优化"""
    
    def __init__(self):
        self.is_running = False
        self.cancel_requested = False
        self.scorer = SimilarityScorer()
        self.time_indexer = TimeIndexer()
    
    def analyze_directory(
        self,
        directory: str,
        threshold: float,
        window_size: int = 5,
        progress_callback: Callable[[int, int], None] = None,
        result_callback: Callable[[Dict], None] = None
    ) -> List[Dict]:
        """
        分析目录下所有图片的相似度
        
        Args:
            directory: 图片目录路径
            threshold: 相似度阈值 (0-100)
            window_size: 滑动窗口半径
            progress_callback: 进度回调 (current, total)
            result_callback: 结果回调 (similar_group)
            
        Returns:
            相似组列表
        """
        self.is_running = True
        self.cancel_requested = False
        
        try:
            # 1. 扫描目录
            files = ImageLoader.get_supported_files(directory)
            if not files:
                return []
            
            total_files = len(files)
            if total_files < 2:
                return []
            
            # 2. 预加载所有图片
            images = []
            skipped = 0
            for i, filepath in enumerate(files):
                if self.cancel_requested:
                    return []
                
                img = ImageLoader.load_image(filepath)
                if img is not None:
                    images.append((str(filepath), img))
                else:
                    skipped += 1
                
                if progress_callback:
                    progress_callback(i + 1 - skipped, total_files - skipped)
            
            if len(images) < 2:
                return []
            
            # 3. 分析模式选择
            if len(images) <= 20 or window_size <= 0:
                # 小数据集或窗口为0时用全量比对
                results = self._run_full_comparison(images, threshold, progress_callback)
            else:
                # 滑动窗口优化
                results = self._run_windowed_comparison(images, threshold, window_size, progress_callback)
            
            # 4. 按相似度排序
            results.sort(key=lambda x: x['composite'], reverse=True)
            
            return results
            
        finally:
            self.is_running = False
    
    def _run_full_comparison(
        self,
        images: List[Tuple[str, np.ndarray]],
        threshold: float,
        progress_callback: Callable[[int, int], None] = None
    ) -> List[Dict]:
        """全量比对 O(n²)"""
        results = []
        total = len(images)
        comparisons = total * (total - 1) // 2
        
        for i in range(total):
            if self.cancel_requested:
                break
            
            file_a, img_a = images[i]
            for j in range(i + 1, total):
                file_b, img_b = images[j]
                
                # 跳过自身比对（防御性检查）
                if file_a == file_b:
                    continue
                
                # 计算相似度
                scores = self.scorer.score_pair(file_a, img_a, file_b, img_b)
                
                if scores['composite'] >= threshold:
                    result = {
                        'file_a': file_a,
                        'file_b': file_b,
                        'composite': scores['composite'],
                        'phash': scores['phash'],
                        'histogram': scores['histogram'],
                        'ssim': scores['ssim'],
                        'index_a': i,
                        'index_b': j
                    }
                    results.append(result)
                
                # 进度回调（每10次比对回调一次）
                if progress_callback and (i * total + j) % 10 == 0:
                    current = i * total + j
                    progress_callback(current, comparisons)
        
        return results
    
    def _run_windowed_comparison(
        self,
        images: List[Tuple[str, np.ndarray]],
        threshold: float,
        window_size: int,
        progress_callback: Callable[[int, int], None] = None
    ) -> List[Dict]:
        """滑动窗口比对 O(n×w)"""
        results = []
        total = len(images)
        
        # 额外抽样：每 skip 张图片抽取一对跨窗口比对
        skip = max(5, total // 20)
        
        for i in range(total):
            if self.cancel_requested:
                break
            
            file_a, img_a = images[i]
            
            # 窗口内比对
            neighbors = TimeIndexer.get_window_neighbors(i, window_size, total)
            for j in neighbors:
                file_b, img_b = images[j]
                
                # 跳过自身比对（防御性检查）
                if file_a == file_b:
                    continue
                
                scores = self.scorer.score_pair(file_a, img_a, file_b, img_b)
                
                if scores['composite'] >= threshold:
                    result = {
                        'file_a': file_a,
                        'file_b': file_b,
                        'composite': scores['composite'],
                        'phash': scores['phash'],
                        'histogram': scores['histogram'],
                        'ssim': scores['ssim'],
                        'index_a': i,
                        'index_b': j
                    }
                    results.append(result)
            
            # 跨窗口抽样（防遗漏）
            if i % skip == 0 and i + window_size * 2 < total:
                j = i + window_size * 2
                file_b, img_b = images[j]
                scores = self.scorer.score_pair(file_a, img_a, file_b, img_b)
                if scores['composite'] >= threshold:
                    result = {
                        'file_a': file_a,
                        'file_b': file_b,
                        'composite': scores['composite'],
                        'phash': scores['phash'],
                        'histogram': scores['histogram'],
                        'ssim': scores['ssim'],
                        'index_a': i,
                        'index_b': j
                    }
                    results.append(result)
            
            # 进度回调
            if progress_callback:
                progress_callback(i + 1, total)
        
        return results
    
    def cancel(self):
        """取消当前分析"""
        self.cancel_requested = True

# ============================================================================
# 6. 业务逻辑层 - 结果管理器
# ============================================================================

class ResultManager:
    """结果管理与导出"""
    
    @staticmethod
    def export_csv(results: List[Dict], output_path: str) -> bool:
        """导出结果到 CSV 文件"""
        try:
            with open(output_path, 'w', newline='', encoding='utf-8-sig') as f:
                writer = csv.writer(f)
                # 写入表头
                writer.writerow([
                    '图片A路径', '图片B路径', 
                    '综合相似度(%)', 'pHash相似度(%)', 
                    '直方图相似度(%)', 'SSIM相似度(%)',
                    '图片A文件名', '图片B文件名'
                ])
                
                # 写入数据
                for result in results:
                    writer.writerow([
                        result['file_a'],
                        result['file_b'],
                        result['composite'],
                        result['phash'],
                        result['histogram'],
                        result['ssim'],
                        os.path.basename(result['file_a']),
                        os.path.basename(result['file_b'])
                    ])
            return True
        except Exception:
            return False
    
    @staticmethod
    def delete_file(filepath: str, current_directory: str = "") -> tuple:
        """删除文件（移动到当前目录下的del子目录）。返回 (success: bool, error_msg: str)"""
        try:
            # 验证源文件存在
            if not os.path.exists(filepath):
                return False, f"文件不存在: {filepath}"
            
            if not current_directory:
                current_directory = os.path.dirname(filepath)
            
            # 创建del子目录
            del_dir = os.path.join(current_directory, "del")
            os.makedirs(del_dir, exist_ok=True)
            
            # 构建目标路径
            filename = os.path.basename(filepath)
            target_path = os.path.join(del_dir, filename)
            
            # 如果目标文件已存在，添加时间戳避免冲突
            if os.path.exists(target_path):
                base, ext = os.path.splitext(filename)
                timestamp = time.strftime("%Y%m%d_%H%M%S")
                new_filename = f"{base}_{timestamp}{ext}"
                target_path = os.path.join(del_dir, new_filename)
            
            # 移动文件到del目录
            shutil.move(filepath, target_path)
            
            # 验证移动结果
            if os.path.exists(filepath):
                return False, f"移动失败: 源文件仍然存在 ({filepath})"
            if not os.path.exists(target_path):
                return False, f"移动失败: 目标文件不存在 ({target_path})"
            
            return True, ""
        except PermissionError as e:
            return False, f"权限不足: {e}"
        except Exception as e:
            return False, f"{type(e).__name__}: {e}"

# ============================================================================
# 7. GUI 层 - 主应用
# ============================================================================

class Application(tk.Tk):
    """主应用程序"""
    
    def __init__(self):
        super().__init__()
        
        self.title("图片相似度对比分析工具")
        self.geometry("1200x700")
        self.minsize(1000, 600)
        
        # 初始化组件
        self.analyze_engine = AnalyzeEngine()
        self.result_manager = ResultManager()
        self.current_results = []
        self.current_directory = ""
        self._deleted_files = set()
        self._sort_column = None
        self._sort_reverse = False
        
        # 线程安全队列
        self.progress_queue = queue.Queue()
        self.result_queue = queue.Queue()
        
        # 创建界面
        self._setup_ui()
        
        # 定时检查队列
        self._check_queues()
    
    def _setup_ui(self):
        """设置用户界面"""
        # 主框架
        main_frame = ttk.Frame(self, padding="10")
        main_frame.grid(row=0, column=0, sticky=(N, S, E, W))
        
        # 配置网格权重
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        main_frame.columnconfigure(0, weight=1)
        main_frame.rowconfigure(2, weight=1)
        
        # 1. 控制面板
        control_frame = ttk.LabelFrame(main_frame, text="分析控制", padding="10")
        control_frame.grid(row=0, column=0, sticky=(E, W), pady=(0, 10))
        control_frame.columnconfigure(1, weight=1)
        
        # 目录选择
        ttk.Label(control_frame, text="图片目录:").grid(row=0, column=0, sticky=W, padx=(0, 5))
        self.dir_var = StringVar()
        self.dir_entry = ttk.Entry(control_frame, textvariable=self.dir_var, width=50)
        self.dir_entry.grid(row=0, column=1, sticky=(E, W), padx=(0, 5))
        ttk.Button(control_frame, text="浏览...", command=self._browse_directory).grid(row=0, column=2)
        
        # 阈值滑块
        ttk.Label(control_frame, text="相似度阈值:").grid(row=1, column=0, sticky=W, padx=(0, 5), pady=(10, 0))
        self.threshold_var = IntVar(value=85)
        self.threshold_scale = ttk.Scale(
            control_frame, 
            from_=0, to=100, 
            variable=self.threshold_var,
            orient=HORIZONTAL,
            length=300
        )
        self.threshold_scale.grid(row=1, column=1, sticky=(E, W), padx=(0, 5), pady=(10, 0))
        self.threshold_label = ttk.Label(control_frame, text="85%")
        self.threshold_label.grid(row=1, column=2, pady=(10, 0))
        self.threshold_scale.configure(command=self._update_threshold_label)
        
        # 窗口大小
        ttk.Label(control_frame, text="滑动窗口:").grid(row=2, column=0, sticky=W, padx=(0, 5), pady=(10, 0))
        self.window_var = IntVar(value=5)
        self.window_spinbox = ttk.Spinbox(
            control_frame,
            from_=0, to=20,
            textvariable=self.window_var,
            width=10
        )
        self.window_spinbox.grid(row=2, column=1, sticky=W, padx=(0, 5), pady=(10, 0))
        ttk.Label(control_frame, text="(0=全量比对，推荐5)").grid(row=2, column=2, sticky=W, pady=(10, 0))
        
        # 按钮区域
        button_frame = ttk.Frame(control_frame)
        button_frame.grid(row=3, column=0, columnspan=3, sticky=(E, W), pady=(15, 0))
        button_frame.columnconfigure(0, weight=1)
        
        self.analyze_button = ttk.Button(button_frame, text="开始分析", command=self._start_analysis)
        self.analyze_button.grid(row=0, column=0, padx=(0, 5))
        
        self.stop_button = ttk.Button(button_frame, text="停止", command=self._stop_analysis, state=DISABLED)
        self.stop_button.grid(row=0, column=1, padx=(0, 5))
        
        self.export_button = ttk.Button(button_frame, text="导出CSV", command=self._export_csv, state=DISABLED)
        self.export_button.grid(row=0, column=2)
        
        # 2. 进度条
        self.progress_var = DoubleVar(value=0.0)
        self.progress_bar = ttk.Progressbar(
            main_frame, 
            variable=self.progress_var,
            maximum=100,
            mode='determinate'
        )
        self.progress_bar.grid(row=1, column=0, sticky=(E, W), pady=(0, 10))
        
        self.progress_label = ttk.Label(main_frame, text="就绪")
        self.progress_label.grid(row=1, column=0, sticky=E, pady=(0, 10), padx=(0, 10))
        
        # 3. 主内容区域 - 使用 PanedWindow 支持左右拖动分割
        content_frame = ttk.PanedWindow(main_frame, orient=HORIZONTAL)
        content_frame.grid(row=2, column=0, sticky=(N, S, E, W))
        
        # 左侧：相似组列表
        list_frame = ttk.LabelFrame(content_frame, text="相似组列表", padding="5")
        list_frame.columnconfigure(0, weight=1)
        list_frame.rowconfigure(0, weight=1)
        
        # Treeview 表格
        columns = ('file_a', 'file_b', 'composite', 'phash', 'histogram', 'ssim')
        self.tree = ttk.Treeview(
            list_frame, 
            columns=columns,
            show='headings',
            selectmode='browse'
        )
        
        # 设置列标题（带排序功能）
        self.tree.heading('file_a', text='图片A', command=lambda: self._sort_by_column('file_a'))
        self.tree.heading('file_b', text='图片B', command=lambda: self._sort_by_column('file_b'))
        self.tree.heading('composite', text='综合相似度', command=lambda: self._sort_by_column('composite'))
        self.tree.heading('phash', text='pHash', command=lambda: self._sort_by_column('phash'))
        self.tree.heading('histogram', text='直方图', command=lambda: self._sort_by_column('histogram'))
        self.tree.heading('ssim', text='SSIM', command=lambda: self._sort_by_column('ssim'))
        
        # 设置列宽
        self.tree.column('file_a', width=150, anchor=W)
        self.tree.column('file_b', width=150, anchor=W)
        self.tree.column('composite', width=80, anchor=CENTER)
        self.tree.column('phash', width=60, anchor=CENTER)
        self.tree.column('histogram', width=60, anchor=CENTER)
        self.tree.column('ssim', width=60, anchor=CENTER)
        
        # 配置已删除行样式
        self.tree.tag_configure('deleted', foreground='gray')
        
        # 滚动条
        tree_scroll = ttk.Scrollbar(list_frame, orient=VERTICAL, command=self.tree.yview)
        self.tree.configure(yscrollcommand=tree_scroll.set)
        
        self.tree.grid(row=0, column=0, sticky=(N, S, E, W))
        tree_scroll.grid(row=0, column=1, sticky=(N, S))
        
        # 绑定选择事件
        self.tree.bind('<<TreeviewSelect>>', self._on_tree_select)
        self.tree.bind('<Double-1>', self._on_tree_double_click)
        
        # 将列表帧加入 PanedWindow
        content_frame.add(list_frame, weight=1)
        
        # 右侧：图片预览
        preview_frame = ttk.LabelFrame(content_frame, text="图片预览", padding="10")
        preview_frame.columnconfigure(0, weight=1)
        preview_frame.rowconfigure(0, weight=1)
        preview_frame.rowconfigure(2, weight=0)
        
        # 图片预览画布（使用只读 Entry 替代 Label，支持文字选中复制）
        self.image_a_label = Entry(preview_frame, font=('Microsoft YaHei', 9),
                                   readonlybackground='SystemButtonFace',
                                   fg='black', justify=CENTER)
        self.image_a_label.insert(0, "图片A")
        self.image_a_label.configure(state='readonly')
        self.image_a_label.grid(row=0, column=0, sticky=(N, S, E, W), pady=(0, 5))
        
        self.image_a_canvas = Canvas(preview_frame, width=400, height=250, bg='white')
        self.image_a_canvas.grid(row=1, column=0, sticky=(N, S, E, W), pady=(0, 10))
        
        self.image_b_label = Entry(preview_frame, font=('Microsoft YaHei', 9),
                                   readonlybackground='SystemButtonFace',
                                   fg='black', justify=CENTER)
        self.image_b_label.insert(0, "图片B")
        self.image_b_label.configure(state='readonly')
        self.image_b_label.grid(row=2, column=0, sticky=(N, S, E, W), pady=(10, 5))
        
        self.image_b_canvas = Canvas(preview_frame, width=400, height=250, bg='white')
        self.image_b_canvas.grid(row=3, column=0, sticky=(N, S, E, W), pady=(0, 10))
        
        # 绑定画布点击事件，点击可查看大图
        self.image_a_canvas.bind('<Button-1>', lambda e: self._on_canvas_click('a'))
        self.image_b_canvas.bind('<Button-1>', lambda e: self._on_canvas_click('b'))
        
        # 预览布局状态
        self.preview_layout = 'vertical'  # 'vertical' 或 'horizontal'
        self._current_file_a = None
        self._current_file_b = None
        
        # 操作按钮
        button_frame = ttk.Frame(preview_frame)
        button_frame.grid(row=4, column=0, sticky=(E, W), pady=(10, 0))
        
        ttk.Button(button_frame, text="打开文件夹A", command=self._open_folder_a).pack(side=LEFT, padx=(0, 5))
        ttk.Button(button_frame, text="打开文件夹B", command=self._open_folder_b).pack(side=LEFT, padx=(0, 5))
        self.layout_btn = ttk.Button(button_frame, text="横排预览", command=self._toggle_preview_layout)
        self.layout_btn.pack(side=LEFT, padx=(0, 5))
        ttk.Button(button_frame, text="删除图片A", command=self._delete_image_a).pack(side=LEFT, padx=(0, 5))
        ttk.Button(button_frame, text="删除图片B", command=self._delete_image_b).pack(side=RIGHT)
        
        # 将预览帧加入 PanedWindow
        content_frame.add(preview_frame, weight=1)
        
        # 4. 状态栏
        self.status_var = StringVar(value="就绪")
        status_bar = ttk.Label(main_frame, textvariable=self.status_var, relief=SUNKEN, anchor=W)
        status_bar.grid(row=3, column=0, sticky=(E, W), pady=(10, 0))
        
        # 存储图片引用（避免被垃圾回收）
        self.current_thumbnails = {'a': None, 'b': None}
        
        # 大图浮层相关
        self._fullscreen_window = None
        self._fullscreen_image = None
        self._fullscreen_label = None
        self._fullscreen_photo = None
        self._fullscreen_mode = None  # 'a' 或 'b'
        self._fullscreen_geometry = None  # 记住浮层位置和大小
    
    def _update_threshold_label(self, value):
        """更新阈值标签"""
        self.threshold_label.config(text=f"{int(float(value))}%")
    
    def _toggle_preview_layout(self):
        """切换预览布局：纵向 <-> 横向"""
        if self.preview_layout == 'vertical':
            self.preview_layout = 'horizontal'
            self.layout_btn.config(text="竖排预览")
        else:
            self.preview_layout = 'vertical'
            self.layout_btn.config(text="横排预览")
        self._apply_preview_layout()
    
    def _apply_preview_layout(self):
        """应用当前预览布局"""
        preview_frame = self.image_a_canvas.master
        
        # 获取 button_frame
        button_frame = None
        for child in preview_frame.winfo_children():
            if isinstance(child, ttk.Frame):
                button_frame = child
                break
        
        # 隐藏所有预览组件
        self.image_a_label.grid_remove()
        self.image_a_canvas.grid_remove()
        self.image_b_label.grid_remove()
        self.image_b_canvas.grid_remove()
        if button_frame:
            button_frame.grid_remove()
        
        # 重置行/列权重
        for r in range(5):
            preview_frame.rowconfigure(r, weight=0)
        for c in range(2):
            preview_frame.columnconfigure(c, weight=0)
        
        if self.preview_layout == 'vertical':
            # 纵向：上下排列
            preview_frame.columnconfigure(0, weight=1)
            preview_frame.rowconfigure(1, weight=1)
            preview_frame.rowconfigure(3, weight=1)
            self.image_a_label.grid(row=0, column=0, sticky=(N, S, E, W), pady=(0, 5))
            self.image_a_canvas.grid(row=1, column=0, sticky=(N, S, E, W), pady=(0, 10))
            self.image_b_label.grid(row=2, column=0, sticky=(N, S, E, W), pady=(10, 5))
            self.image_b_canvas.grid(row=3, column=0, sticky=(N, S, E, W), pady=(0, 10))
            if button_frame:
                button_frame.grid(row=4, column=0, sticky=(E, W), pady=(10, 0))
        else:
            # 横向：左右排列
            preview_frame.columnconfigure(0, weight=1)
            preview_frame.columnconfigure(1, weight=1)
            preview_frame.rowconfigure(1, weight=1)
            self.image_a_label.grid(row=0, column=0, sticky=(N, S, E, W), pady=(0, 5))
            self.image_a_canvas.grid(row=1, column=0, sticky=(N, S, E, W), pady=(0, 10))
            self.image_b_label.grid(row=0, column=1, sticky=(N, S, E, W), pady=(0, 5), padx=(10, 0))
            self.image_b_canvas.grid(row=1, column=1, sticky=(N, S, E, W), pady=(0, 10), padx=(10, 0))
            if button_frame:
                button_frame.grid(row=2, column=0, columnspan=2, sticky=(E, W), pady=(10, 0))
        
        # 重新绘制缩略图
        if self._current_file_a and self._current_file_b:
            self._update_preview(self._current_file_a, self._current_file_b)
    
    def _on_canvas_click(self, which: str):
        """画布点击事件：打开大图浮层"""
        filepath = self._current_file_a if which == 'a' else self._current_file_b
        if not filepath or not os.path.exists(filepath):
            return
        if filepath in self._deleted_files:
            return
        self._show_fullscreen(initial=which)
    
    def _show_fullscreen(self, initial: str = 'a'):
        """打开双图对比浮层"""
        if not self._current_file_a or not self._current_file_b:
            return
        
        # 如果已有浮层，先保存几何信息再关闭
        if self._fullscreen_window and self._fullscreen_window.winfo_exists():
            self._fullscreen_geometry = self._fullscreen_window.geometry()
            self._fullscreen_window.destroy()
        
        # 创建浮层窗口
        overlay = Toplevel(self)
        overlay.title("图片对比预览")
        if self._fullscreen_geometry:
            overlay.geometry(self._fullscreen_geometry)
        else:
            overlay.geometry("1100x600")
        overlay.minsize(500, 350)
        overlay.configure(bg='#1a1a1a')
        
        # 存储文件路径
        overlay._file_a = self._current_file_a
        overlay._file_b = self._current_file_b
        
        # ---- 关闭辅助函数 ----
        def close_overlay():
            self._fullscreen_geometry = overlay.geometry()
            overlay.destroy()
        
        # 窗口关闭按钮也保存几何
        overlay.protocol('WM_DELETE_WINDOW', close_overlay)
        
        # 顶部标题栏（使用只读 Entry 替代 Label，支持文字选中复制）
        title_frame = Frame(overlay, bg='#1a1a1a')
        title_frame.pack(fill=X, padx=10, pady=(10, 5))
        
        label_a = Entry(title_frame, font=('Microsoft YaHei', 11, 'bold'),
                        readonlybackground='#1a1a1a', fg='#4fc3f7',
                        bd=0, highlightthickness=0)
        label_a.insert(0, f"图片A: {os.path.basename(overlay._file_a)}")
        label_a.configure(state='readonly')
        label_a.pack(side=LEFT)
        
        label_b = Entry(title_frame, font=('Microsoft YaHei', 11, 'bold'),
                        readonlybackground='#1a1a1a', fg='#ff8a65',
                        bd=0, highlightthickness=0)
        label_b.insert(0, f"图片B: {os.path.basename(overlay._file_b)}")
        label_b.configure(state='readonly')
        label_b.pack(side=RIGHT)
        
        hint = Label(
            title_frame, text="ESC / 点击关闭",
            fg='#888888', bg='#1a1a1a',
            font=('Microsoft YaHei', 9)
        )
        hint.pack(side=RIGHT, padx=(0, 30))
        
        # 双图区域
        img_area = Frame(overlay, bg='#000000')
        img_area.pack(fill=BOTH, expand=True, padx=10, pady=(0, 5))
        img_area.columnconfigure(0, weight=1)
        img_area.columnconfigure(1, weight=1)
        img_area.rowconfigure(0, weight=1)
        
        # 左画布 - 图片A
        canvas_a = Canvas(img_area, bg='#000000', highlightthickness=0)
        canvas_a.grid(row=0, column=0, sticky=(N, S, E, W), padx=(0, 2))
        overlay._canvas_a = canvas_a
        
        # 右画布 - 图片B
        canvas_b = Canvas(img_area, bg='#000000', highlightthickness=0)
        canvas_b.grid(row=0, column=1, sticky=(N, S, E, W), padx=(2, 0))
        overlay._canvas_b = canvas_b
        
        # -- 底部删除按钮栏 --
        btn_frame = Frame(overlay, bg='#1a1a1a')
        btn_frame.pack(fill=X, padx=10, pady=(0, 10))
        
        del_a_btn = Button(
            btn_frame, text="删除图片A",
            bg='#c62828', fg='white',
            activebackground='#e53935', activeforeground='white',
            relief=FLAT, font=('Microsoft YaHei', 9, 'bold'),
            padx=12, pady=4, bd=0,
            command=lambda: self._fullscreen_delete(overlay, 'a')
        )
        del_a_btn.pack(side=LEFT)
        
        del_b_btn = Button(
            btn_frame, text="删除图片B",
            bg='#c62828', fg='white',
            activebackground='#e53935', activeforeground='white',
            relief=FLAT, font=('Microsoft YaHei', 9, 'bold'),
            padx=12, pady=4, bd=0,
            command=lambda: self._fullscreen_delete(overlay, 'b')
        )
        del_b_btn.pack(side=RIGHT)
        
        # -- 绑定关闭操作 --
        # 单击标题栏区域或图片区域关闭浮层（不在 overlay 上绑，避免事件冒泡误关闭）
        title_frame.bind('<Button-1>', lambda e: close_overlay())
        img_area.bind('<Button-1>', lambda e: close_overlay())
        hint.bind('<Button-1>', lambda e: close_overlay())
        # ESC 关闭
        overlay.bind('<Escape>', lambda e: close_overlay())
        # 恢复删除按钮的 command（如果被覆盖过则重置）
        del_a_btn.configure(command=lambda: self._fullscreen_delete(overlay, 'a'))
        del_b_btn.configure(command=lambda: self._fullscreen_delete(overlay, 'b'))
        
        # 加载原图
        overlay._raw_a = Image.open(overlay._file_a)
        overlay._raw_b = Image.open(overlay._file_b)
        overlay._photo_a = None
        overlay._photo_b = None
        
        # 缩放重绘
        overlay.bind('<Configure>', lambda e: self._fullscreen_redraw(overlay))
        canvas_a.bind('<Configure>', lambda e: self._fullscreen_redraw(overlay))
        canvas_b.bind('<Configure>', lambda e: self._fullscreen_redraw(overlay))
        
        self._fullscreen_redraw(overlay)
        self._fullscreen_window = overlay
    
    def _fullscreen_delete(self, overlay, which: str):
        """从浮层中移动图片到del子目录"""
        try:
            filepath = overlay._file_a if which == 'a' else overlay._file_b
            filename = os.path.basename(filepath)
            
            if not messagebox.askyesno("确认移除", f"确定要将「{filename}」移入 del 子目录吗？\n源路径: {filepath}", parent=overlay):
                return
            
            # 先关闭 PIL Image 对象释放文件句柄（避免 Windows 文件锁定）
            if hasattr(overlay, '_raw_a'):
                overlay._raw_a.close()
            if hasattr(overlay, '_raw_b'):
                overlay._raw_b.close()
            
            # 保存几何信息并关闭浮层
            self._fullscreen_geometry = overlay.geometry()
            overlay.destroy()
            
            # 浮层关闭后再移动文件
            success, err = ResultManager.delete_file(filepath, self.current_directory)
            if success:
                # 从主界面 Treeview 中标记为已删除
                self._remove_items_with_file(filepath)
                self._show_auto_dismiss("已移除", f"「{filename}」已移入 del 子目录")
            else:
                messagebox.showerror("移除失败", f"无法移动「{filename}」\n{err}\n\n源路径: {filepath}\n当前目录: {self.current_directory}")
        except Exception as e:
            messagebox.showerror("错误", f"全屏删除时发生异常:\n{traceback.format_exc()}")
    
    def _fullscreen_redraw(self, overlay):
        """重绘浮层双图（响应窗口缩放）"""
        if not hasattr(overlay, '_raw_a'):
            return
        
        for which, canvas, raw_key, photo_key in [
            ('a', overlay._canvas_a, '_raw_a', '_photo_a'),
            ('b', overlay._canvas_b, '_raw_b', '_photo_b')
        ]:
            canvas.delete("all")
            img = getattr(overlay, raw_key, None)
            if img is None:
                continue
            
            overlay.update_idletasks()
            cw = canvas.winfo_width()
            ch = canvas.winfo_height()
            
            if cw < 5 or ch < 5:
                cw, ch = 400, 300
            
            img_w, img_h = img.size
            ratio = min(cw / img_w, ch / img_h)
            new_w = int(img_w * ratio)
            new_h = int(img_h * ratio)
            
            resized = img.resize((new_w, new_h), Image.LANCZOS)
            photo = ImageTk.PhotoImage(resized)
            
            canvas.create_image(cw // 2, ch // 2, image=photo, anchor=CENTER)
            setattr(overlay, photo_key, photo)
    
    def _browse_directory(self):
        """浏览目录"""
        directory = filedialog.askdirectory(title="选择图片目录")
        if directory:
            self.dir_var.set(directory)
            self.current_directory = directory
    
    def _start_analysis(self):
        """开始分析"""
        directory = self.dir_var.get().strip()
        if not directory or not os.path.isdir(directory):
            messagebox.showerror("错误", "请选择有效的图片目录")
            return
        
        # 检查目录中是否有图片
        files = ImageLoader.get_supported_files(directory)
        if len(files) < 2:
            messagebox.showerror("错误", f"目录中只找到 {len(files)} 张支持的图片，至少需要 2 张")
            return
        
        # 禁用按钮，启用停止按钮
        self.analyze_button.config(state=DISABLED)
        self.stop_button.config(state=NORMAL)
        self.export_button.config(state=DISABLED)
        
        # 清空结果
        self.tree.delete(*self.tree.get_children())
        self.current_results = []
        self.current_directory = directory
        self._deleted_files.clear()
        self._clear_preview()
        
        # 获取参数
        threshold = self.threshold_var.get()
        window_size = self.window_var.get()
        
        # 更新状态
        self.status_var.set(f"正在分析 {len(files)} 张图片...")
        self.progress_var.set(0.0)
        self.progress_label.config(text="0/0")
        
        # 启动分析线程
        thread = threading.Thread(
            target=self._analysis_thread,
            args=(directory, threshold, window_size),
            daemon=True
        )
        thread.start()
    
    def _analysis_thread(self, directory: str, threshold: float, window_size: int):
        """分析线程"""
        try:
            results = self.analyze_engine.analyze_directory(
                directory=directory,
                threshold=threshold,
                window_size=window_size,
                progress_callback=self._progress_callback,
                result_callback=self._result_callback
            )
            
            # 将结果逐个放入结果队列（analyze_directory 内部未调用 result_callback）
            for result in results:
                self.result_queue.put(result)
            
            # 分析完成
            self.progress_queue.put(('complete', len(results)))
            
        except Exception as e:
            self.progress_queue.put(('error', str(e)))
    
    def _progress_callback(self, current: int, total: int):
        """进度回调（从工作线程调用）"""
        self.progress_queue.put(('progress', (current, total)))
    
    def _result_callback(self, result: Dict):
        """结果回调（从工作线程调用）"""
        self.result_queue.put(result)
    
    def _check_queues(self):
        """定时检查队列（主线程）"""
        # 处理进度更新
        while not self.progress_queue.empty():
            msg_type, data = self.progress_queue.get_nowait()
            
            if msg_type == 'progress':
                current, total = data
                percent = (current / total) * 100 if total > 0 else 0
                self.progress_var.set(percent)
                self.progress_label.config(text=f"{current}/{total}")
                
            elif msg_type == 'complete':
                count = data
                self.status_var.set(f"分析完成，共发现 {count} 组相似图片")
                self.progress_var.set(100.0)
                self.progress_label.config(text="完成")
                
                # 恢复按钮状态
                self.analyze_button.config(state=NORMAL)
                self.stop_button.config(state=DISABLED)
                self.export_button.config(state=NORMAL if count > 0 else DISABLED)
                
            elif msg_type == 'error':
                error_msg = data
                messagebox.showerror("分析错误", f"分析过程中发生错误:\n{error_msg}")
                
                # 恢复按钮状态
                self.analyze_button.config(state=NORMAL)
                self.stop_button.config(state=DISABLED)
                self.progress_var.set(0.0)
                self.progress_label.config(text="错误")
                self.status_var.set("分析失败")
        
        # 处理结果更新
        while not self.result_queue.empty():
            result = self.result_queue.get_nowait()
            self.current_results.append(result)
            
            # 添加到 Treeview
            file_a_name = os.path.basename(result['file_a'])
            file_b_name = os.path.basename(result['file_b'])
            
            # 如果涉及已删除文件，自动标记删除线
            fa_display = file_a_name
            fb_display = file_b_name
            row_tags = [result['file_a'], result['file_b']]
            if result['file_a'] in self._deleted_files:
                fa_display = '~~' + fa_display + '~~'
                row_tags.append('deleted')
            if result['file_b'] in self._deleted_files:
                fb_display = '~~' + fb_display + '~~'
                if 'deleted' not in row_tags:
                    row_tags.append('deleted')
            
            self.tree.insert(
                '', 'end',
                values=(
                    fa_display,
                    fb_display,
                    f"{result['composite']}%",
                    f"{result['phash']}%",
                    f"{result['histogram']}%",
                    f"{result['ssim']}%"
                ),
                tags=tuple(row_tags)
            )
        
        # 继续定时检查
        self.after(100, self._check_queues)
    
    def _stop_analysis(self):
        """停止分析"""
        self.analyze_engine.cancel()
        self.status_var.set("分析已停止")
        self.analyze_button.config(state=NORMAL)
        self.stop_button.config(state=DISABLED)
    
    def _on_tree_select(self, event):
        """树形视图选择事件"""
        selection = self.tree.selection()
        if not selection:
            return
        
        item = selection[0]
        values = self.tree.item(item, 'values')
        tags = self.tree.item(item, 'tags')
        
        if len(tags) >= 2:
            file_a, file_b = tags[0], tags[1]
            self._update_preview(file_a, file_b)
    
    def _on_tree_double_click(self, event):
        """双击树形视图条目，打开图片对比预览浮层"""
        selection = self.tree.selection()
        if not selection:
            return
        item = selection[0]
        tags = self.tree.item(item, 'tags')
        if len(tags) >= 2:
            file_a, file_b = tags[0], tags[1]
            # 跳过已删除的文件
            if file_a in self._deleted_files or file_b in self._deleted_files:
                return
            if not os.path.exists(file_a) or not os.path.exists(file_b):
                return
            # 先更新主界面预览（设置 current_file_a/b），再打开浮层
            self._update_preview(file_a, file_b)
            self._show_fullscreen()
    
    def _update_preview(self, file_a: str, file_b: str):
        """更新图片预览"""
        # 存储当前文件路径
        self._current_file_a = file_a
        self._current_file_b = file_b
        
        # 加载缩略图（已删除文件显示提示）
        self.image_a_canvas.delete("all")
        self.image_b_canvas.delete("all")
        
        if file_a in self._deleted_files or not os.path.exists(file_a):
            self.image_a_canvas.create_text(
                200, 125,
                text="[ 已删除 ]",
                fill='gray', font=('Microsoft YaHei', 14, 'italic')
            )
            self._set_label_text(self.image_a_label, f"图片A: {os.path.basename(file_a)} [已删除]")
        else:
            thumb_a = ImageLoader.load_thumbnail(Path(file_a))
            if thumb_a:
                self.image_a_canvas.create_image(200, 125, image=thumb_a, anchor=CENTER)
                self.current_thumbnails['a'] = thumb_a
            self._set_label_text(self.image_a_label, f"图片A: {os.path.basename(file_a)}")
        
        if file_b in self._deleted_files or not os.path.exists(file_b):
            self.image_b_canvas.create_text(
                200, 125,
                text="[ 已删除 ]",
                fill='gray', font=('Microsoft YaHei', 14, 'italic')
            )
            self._set_label_text(self.image_b_label, f"图片B: {os.path.basename(file_b)} [已删除]")
        else:
            thumb_b = ImageLoader.load_thumbnail(Path(file_b))
            if thumb_b:
                self.image_b_canvas.create_image(200, 125, image=thumb_b, anchor=CENTER)
                self.current_thumbnails['b'] = thumb_b
            self._set_label_text(self.image_b_label, f"图片B: {os.path.basename(file_b)}")
    
    def _set_label_text(self, entry, text: str):
        """设置只读 Entry 的文本（支持选中复制）"""
        entry.configure(state='normal')
        entry.delete(0, END)
        entry.insert(0, text)
        entry.configure(state='readonly')
    
    def _show_auto_dismiss(self, title: str, message: str, duration_ms: int = 2000):
        """显示自动消失的通知弹窗（2秒后自动关闭，也可手动点击确定）"""
        dialog = Toplevel(self)
        dialog.title(title)
        dialog.resizable(False, False)
        dialog.transient(self)
        dialog.grab_set()
        
        # 居中于主窗口
        dialog.update_idletasks()
        x = self.winfo_rootx() + (self.winfo_width() - 320) // 2
        y = self.winfo_rooty() + (self.winfo_height() - 120) // 2
        dialog.geometry(f"320x120+{x}+{y}")
        
        frame = ttk.Frame(dialog, padding=20)
        frame.pack(fill=BOTH, expand=True)
        
        ttk.Label(frame, text=message, font=('Microsoft YaHei', 10),
                  wraplength=280, justify=CENTER).pack(pady=(5, 15))
        
        btn = ttk.Button(frame, text="确定", command=dialog.destroy)
        btn.pack()
        
        # duration_ms 毫秒后自动关闭
        dialog.after(duration_ms, dialog.destroy)
        dialog.wait_window()
    
    def _clear_preview(self):
        """清空预览"""
        self.image_a_canvas.delete("all")
        self.image_b_canvas.delete("all")
        self._set_label_text(self.image_a_label, "图片A")
        self._set_label_text(self.image_b_label, "图片B")
        self.current_thumbnails = {'a': None, 'b': None}
    
    def _open_folder_a(self):
        """打开图片A所在文件夹"""
        selection = self.tree.selection()
        if selection:
            item = selection[0]
            tags = self.tree.item(item, 'tags')
            if tags and len(tags) >= 1:
                filepath = tags[0]
                self._open_file_location(filepath)
    
    def _open_folder_b(self):
        """打开图片B所在文件夹"""
        selection = self.tree.selection()
        if selection:
            item = selection[0]
            tags = self.tree.item(item, 'tags')
            if tags and len(tags) >= 2:
                filepath = tags[1]
                self._open_file_location(filepath)
    
    def _open_file_location(self, filepath: str):
        """打开文件所在位置"""
        try:
            # Windows 打开文件夹并选中文件
            os.startfile(os.path.dirname(filepath))
        except Exception:
            messagebox.showerror("错误", "无法打开文件夹")
    
    def _delete_image_a(self):
        """移动图片A到del子目录"""
        try:
            selection = self.tree.selection()
            if not selection:
                messagebox.showwarning("提示", "请先在相似组列表中选择一个条目")
                return
            item = selection[0]
            tags = self.tree.item(item, 'tags')
            if tags and len(tags) >= 1:
                filepath = tags[0]
                filename = os.path.basename(filepath)
                if not messagebox.askyesno("确认移除", f"确定要将「{filename}」移入 del 子目录吗？\n源路径: {filepath}"):
                    return
                success, err = ResultManager.delete_file(filepath, self.current_directory)
                if success:
                    self._remove_items_with_file(filepath)
                    self._show_auto_dismiss("成功", f"「{filename}」已移入 del 子目录")
                else:
                    messagebox.showerror("错误", f"移除失败：{err}\n\n源路径: {filepath}\n当前目录: {self.current_directory}")
        except Exception as e:
            messagebox.showerror("错误", f"删除图片A时发生异常:\n{traceback.format_exc()}")
    
    def _delete_image_b(self):
        """移动图片B到del子目录"""
        try:
            selection = self.tree.selection()
            if not selection:
                messagebox.showwarning("提示", "请先在相似组列表中选择一个条目")
                return
            item = selection[0]
            tags = self.tree.item(item, 'tags')
            if tags and len(tags) >= 2:
                filepath = tags[1]
                filename = os.path.basename(filepath)
                if not messagebox.askyesno("确认移除", f"确定要将「{filename}」移入 del 子目录吗？\n源路径: {filepath}"):
                    return
                success, err = ResultManager.delete_file(filepath, self.current_directory)
                if success:
                    self._remove_items_with_file(filepath)
                    self._show_auto_dismiss("成功", f"「{filename}」已移入 del 子目录")
                else:
                    messagebox.showerror("错误", f"移除失败：{err}\n\n源路径: {filepath}\n当前目录: {self.current_directory}")
        except Exception as e:
            messagebox.showerror("错误", f"删除图片B时发生异常:\n{traceback.format_exc()}")
    
    def _remove_items_with_file(self, filepath: str):
        """将树形视图中包含指定文件的所有项标记为已删除（灰色+删除线）"""
        self._deleted_files.add(filepath)
        for child in self.tree.get_children():
            tags = self.tree.item(child, 'tags')
            if filepath not in tags:
                continue
            values = list(self.tree.item(child, 'values'))
            for i, tag_path in enumerate(tags):
                if tag_path in self._deleted_files and i < len(values) and not str(values[i]).startswith('~~'):
                    values[i] = '~~' + str(values[i]) + '~~'
            new_tags = list(tags)
            if 'deleted' not in new_tags:
                new_tags.append('deleted')
            self.tree.item(child, values=tuple(values), tags=tuple(new_tags))
        self._clear_preview()
    
    def _sort_by_column(self, column: str):
        """按指定列排序 Treeview 内容"""
        # 切换排序方向
        if self._sort_column == column:
            self._sort_reverse = not self._sort_reverse
        else:
            self._sort_column = column
            self._sort_reverse = False
        
        # 获取所有数据
        items = [(self.tree.item(child, 'values'), self.tree.item(child, 'tags'), child) 
                 for child in self.tree.get_children('')]
        
        # 确定列索引
        column_index = {
            'file_a': 0, 'file_b': 1, 'composite': 2, 
            'phash': 3, 'histogram': 4, 'ssim': 5
        }[column]
        
        # 定义排序键函数
        def sort_key(item):
            value = item[0][column_index]  # 获取单元格值
            if column in ('composite', 'phash', 'histogram', 'ssim'):
                # 数值列：提取数字部分
                try:
                    return float(value.rstrip('%'))
                except:
                    return 0.0
            else:
                # 文本列：按文件名排序
                return value
        
        # 排序
        items.sort(key=sort_key, reverse=self._sort_reverse)
        
        # 重新插入排序后的数据
        for i, (values, tags, child) in enumerate(items):
            self.tree.move(child, '', i)
        
        # 更新列标题箭头
        self._update_column_headers()
    
    def _update_column_headers(self):
        """更新列标题显示排序箭头"""
        for col in ('file_a', 'file_b', 'composite', 'phash', 'histogram', 'ssim'):
            text = self.tree.heading(col, 'text')
            # 移除现有箭头
            if ' ↑' in text or ' ↓' in text:
                text = text[:-2]
            
            # 添加新箭头
            if col == self._sort_column:
                arrow = ' ↓' if self._sort_reverse else ' ↑'
                self.tree.heading(col, text=text + arrow)
            else:
                self.tree.heading(col, text=text)
    
    def _export_csv(self):
        """导出结果到 CSV"""
        if not self.current_results:
            messagebox.showwarning("警告", "没有可导出的结果")
            return
        
        # 选择保存位置
        filename = filedialog.asksaveasfilename(
            title="保存结果",
            defaultextension=".csv",
            filetypes=[("CSV 文件", "*.csv"), ("所有文件", "*.*")]
        )
        
        if filename:
            if ResultManager.export_csv(self.current_results, filename):
                messagebox.showinfo("成功", f"结果已导出到:\n{filename}")
            else:
                messagebox.showerror("错误", "导出失败")

# ============================================================================
# 8. 主程序入口
# ============================================================================

def main():
    """主函数"""
    # 检查依赖
    try:
        import numpy as np
        from PIL import Image
        import cv2
        import imagehash
    except ImportError as e:
        print(f"缺少依赖库: {e}")
        print("请安装以下库:")
        print("  pip install opencv-python pillow imagehash numpy")
        return
    
    # 创建并运行应用
    app = Application()
    app.mainloop()

if __name__ == "__main__":
    main()