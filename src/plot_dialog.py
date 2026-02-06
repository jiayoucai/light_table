import sys
import os
import time
from PyQt5.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QToolButton, 
                             QMenu, QAction, QFileDialog, QMessageBox, QApplication, QLabel)
from PyQt5.QtCore import Qt
from matplotlib.backends.backend_qt5agg import FigureCanvasQTAgg as FigureCanvas
from matplotlib.backends.backend_qt5agg import NavigationToolbar2QT as NavigationToolbar
from matplotlib.figure import Figure
import matplotlib.pyplot as plt
import pandas as pd
import numpy as np

# 设置中文字体支持
plt.rcParams['font.sans-serif'] = ['SimHei', 'Segoe UI', 'Microsoft YaHei', 'Arial Unicode MS']
plt.rcParams['axes.unicode_minus'] = False

class PlotDialog(QDialog):
    def __init__(self, data, x_cols, y_cols, chart_type, theme_mgr, parent=None):
        super().__init__(parent)
        self.data = data
        self.x_cols = x_cols
        self.y_cols = y_cols
        self.chart_type = chart_type
        self.theme_mgr = theme_mgr
        
        # 窗口设置
        cn_names = {
            "line plot": "折线图", "scatter": "散点图", "bar": "条形图/柱状图",
            "histogram": "直方图", "pie": "饼图", "boxplot": "箱线图",
            "area": "面积图", "violinplot": "小提琴图", "errorbar": "误差棒图",
            "hexbin": "六边形分箱图"
        }
        self.cn_type = cn_names.get(chart_type, chart_type)
        dim_info = f"{len(x_cols)}X, {len(y_cols)}Y"
        self.setWindowTitle(f"绘图: {self.cn_type} ({dim_info})")
        self.resize(1000, 700)
        
        # 主布局
        self.layout = QVBoxLayout(self)
        self.layout.setContentsMargins(10, 10, 10, 10)
        self.layout.setSpacing(10)
        
        # 工具栏布局
        self.toolbar_layout = QHBoxLayout()
        
        # 保存按钮
        self.save_btn = QToolButton(self)
        self.save_btn.setText("保存图表")
        self.save_btn.setPopupMode(QToolButton.InstantPopup)
        self.save_menu = QMenu(self)
        
        save_png = QAction("导出为 PNG (300 DPI)", self)
        save_png.triggered.connect(lambda: self.export_chart('png'))
        
        save_jpg = QAction("导出为 JPEG (Quality 95, 300 DPI)", self)
        save_jpg.triggered.connect(lambda: self.export_chart('jpg'))
        
        self.save_menu.addAction(save_png)
        self.save_menu.addAction(save_jpg)
        self.save_btn.setMenu(self.save_menu)
        
        self.toolbar_layout.addWidget(self.save_btn)
        self.toolbar_layout.addStretch()
        
        # 关闭按钮
        self.close_btn = QToolButton(self)
        self.close_btn.setText("关闭")
        self.close_btn.clicked.connect(self.close)
        self.toolbar_layout.addWidget(self.close_btn)
        
        self.layout.addLayout(self.toolbar_layout)
        
        # 图表画布
        self.figure = Figure(figsize=(8, 6), dpi=100)
        self.canvas = FigureCanvas(self.figure)
        self.layout.addWidget(self.canvas)
        
        # Matplotlib 标准工具栏 (可选，放在底部)
        self.mpl_toolbar = NavigationToolbar(self.canvas, self)
        # 优化工具栏布局和间距
        self.mpl_toolbar.setContentsMargins(5, 5, 5, 5)
        self.layout.addWidget(self.mpl_toolbar)
        
        # 应用主题样式
        self.apply_theme()
        
        # 监听主题切换信号
        self.theme_mgr.theme_changed.connect(self.on_theme_changed)
        
        # 绘图
        self.plot()

    def on_theme_changed(self):
        """响应主题切换信号"""
        self.apply_theme()
        self.plot()

    def apply_theme(self):
        """应用主题到对话框和 Matplotlib"""
        qss = self.theme_mgr.get_qss()
        
        # 针对工具栏（红框标注区域）进行视觉优化
        colors = self.theme_mgr.DARK_COLORS if self.theme_mgr.is_dark else self.theme_mgr.LIGHT_COLORS
        toolbar_qss = f"""
            NavigationToolbar {{
                background-color: {colors['--bg-widget']};
                border: 1px solid {colors['--border']};
                border-radius: 6px;
                padding: 4px;
                min-height: 40px;
            }}
            NavigationToolbar QToolButton {{
                background-color: transparent;
                border: 1px solid transparent;
                border-radius: 4px;
                margin: 2px;
                padding: 4px;
                min-width: 28px;
                min-height: 28px;
            }}
            NavigationToolbar QToolButton:hover {{
                background-color: {colors['--accent-hover']};
                border: 1px solid {colors['--accent']};
            }}
            NavigationToolbar QToolButton:pressed {{
                background-color: {colors['--active-bg']};
            }}
            NavigationToolbar QLabel {{
                color: {colors['--text-main']};
                font-weight: bold;
                font-size: 10pt;
                margin-left: 10px;
                margin-right: 10px;
            }}
        """
        
        self.setStyleSheet(qss + toolbar_qss)
        self.theme_mgr.set_window_dark_mode(self, self.theme_mgr.is_dark)
        
        # Matplotlib 样式
        if self.theme_mgr.is_dark:
            plt.style.use('dark_background')
            self.figure.set_facecolor('#2d2d2d')
        else:
            plt.style.use('default')
            self.figure.set_facecolor('#ffffff')
        
        # 确保现有 figure 的背景色也更新
        self.figure.patch.set_facecolor(self.figure.get_facecolor())

    def showEvent(self, event):
        """窗口显示时再次确保深色模式应用成功"""
        super().showEvent(event)
        if self.theme_mgr:
            from PyQt5.QtCore import QTimer
            QTimer.singleShot(50, lambda: self.theme_mgr.set_window_dark_mode(self, self.theme_mgr.is_dark))
        self.canvas.draw_idle()
            
    def keyPressEvent(self, event):
        """按 ESC 键关闭窗口"""
        if event.key() == Qt.Key_Escape:
            self.close()
        else:
            super().keyPressEvent(event)

    def plot(self):
        """核心绘图逻辑"""
        self.figure.clear()
        
        try:
            # 数据预检查：确保 y_cols 存在且有效
            y_cols_to_plot = [c for c in self.y_cols if c in self.data.columns]
            if not y_cols_to_plot and self.chart_type != "histogram":
                # 如果没选 Y 轴且不是直方图，尝试用所有数值列
                y_cols_to_plot = self.data.select_dtypes(include=[np.number]).columns.tolist()
            
            if not y_cols_to_plot and self.chart_type != "pie":
                 raise ValueError("没有可用的数值列进行绘图")

            # 准备 X 数据 (取第一个 X 列，如果没有则使用索引)
            if self.x_cols and self.x_cols[0] in self.data.columns:
                x_data = self.data[self.x_cols[0]]
                x_label = self.x_cols[0]
            else:
                x_data = np.arange(len(self.data))
                x_label = "Index"

            # 处理饼图 (单轴/无轴)
            if self.chart_type == "pie":
                ax = self.figure.add_subplot(111)
                col = y_cols_to_plot[0] if y_cols_to_plot else self.data.columns[0]
                counts = self.data[col].value_counts()
                if len(counts) > 20: # 限制类别数量
                    counts = counts.head(20)
                ax.pie(counts, labels=counts.index, autopct='%1.1f%%', startangle=90, shadow=False)
                ax.axis('equal') # 保证饼图是圆的
                # 移除标题
            
            # 处理直方图 (单轴 - 通常只有 X 轴)
            elif self.chart_type == "histogram":
                ax = self.figure.add_subplot(111)
                for col in y_cols_to_plot:
                    # 自动过滤掉非数值列
                    if pd.api.types.is_numeric_dtype(self.data[col]):
                        ax.hist(self.data[col].dropna(), bins=20, alpha=0.5, label=col)
                # 设置 X 轴为被统计的列名
                x_label_hist = ", ".join(y_cols_to_plot[:2]) + ("..." if len(y_cols_to_plot) > 2 else "")
                ax.set_xlabel(x_label_hist)
                ax.set_ylabel("频数/频率")
                # 移除标题
                handles, labels = ax.get_legend_handles_labels()
                if handles and labels:
                    ax.legend()

            # 处理六边形分箱图 (双轴)
            elif self.chart_type == "hexbin":
                ax = self.figure.add_subplot(111)
                if len(y_cols_to_plot) >= 1:
                    y_col = y_cols_to_plot[0]
                    # 确保 X 和 Y 都是数值
                    if pd.api.types.is_numeric_dtype(x_data) and pd.api.types.is_numeric_dtype(self.data[y_col]):
                        hb = ax.hexbin(x_data, self.data[y_col], gridsize=20, cmap='viridis', mincnt=1)
                        self.figure.colorbar(hb, ax=ax, label='计数')
                        ax.set_xlabel(x_label)
                        ax.set_ylabel(y_col)
                        # 移除标题
                    else:
                        raise ValueError("六边形分箱图需要 X 和 Y 轴均为数值类型")

            # 处理常规双轴图表
            else:
                ax = self.figure.add_subplot(111)
                
                if self.chart_type == "line plot":
                    for col in y_cols_to_plot:
                        ax.plot(x_data, self.data[col], label=col, marker='o', markersize=4, linewidth=1.5)
                
                elif self.chart_type == "scatter":
                    for col in y_cols_to_plot:
                        ax.scatter(x_data, self.data[col], label=col, alpha=0.6, edgecolors='w')
                
                elif self.chart_type == "bar":
                    x_indices = np.arange(len(x_data))
                    width = 0.8 / len(y_cols_to_plot)
                    for i, col in enumerate(y_cols_to_plot):
                        ax.bar(x_indices + (i - len(y_cols_to_plot)/2 + 0.5) * width, 
                               self.data[col], width=width, label=col)
                    ax.set_xticks(x_indices)
                    ax.set_xticklabels(x_data, rotation=45, ha='right')
                
                elif self.chart_type == "boxplot":
                    valid_data = [self.data[col].dropna() for col in y_cols_to_plot if pd.api.types.is_numeric_dtype(self.data[col])]
                    tick_labels = [col for col in y_cols_to_plot if pd.api.types.is_numeric_dtype(self.data[col])]
                    if valid_data:
                        ax.boxplot(valid_data, tick_labels=tick_labels)
                    else:
                        raise ValueError("箱线图需要至少一个数值列")
                
                elif self.chart_type == "area":
                    ax.stackplot(x_data, [self.data[col] for col in y_cols_to_plot], labels=y_cols_to_plot, alpha=0.5)
                
                elif self.chart_type == "violinplot":
                    valid_data = [self.data[col].dropna() for col in y_cols_to_plot if pd.api.types.is_numeric_dtype(self.data[col])]
                    if valid_data:
                        ax.violinplot(valid_data, showmeans=True)
                        ax.set_xticks(np.arange(1, len(valid_data) + 1))
                        ax.set_xticklabels([y_cols_to_plot[i] for i, d in enumerate(y_cols_to_plot) if pd.api.types.is_numeric_dtype(self.data[d])])
                
                elif self.chart_type == "errorbar":
                    for col in y_cols_to_plot:
                        if pd.api.types.is_numeric_dtype(self.data[col]):
                            y_std = self.data[col].std()
                            ax.errorbar(x_data, self.data[col], yerr=y_std/5, label=col, fmt='-o', capsize=3)

                # 通用修饰 (非饼图)
                ax.set_xlabel(x_label)
                # 设置 Y 轴标签为选中的列名
                y_label = ", ".join(y_cols_to_plot[:2]) + ("..." if len(y_cols_to_plot) > 2 else "")
                ax.set_ylabel(y_label)
                # 移除标题
                
                # 检查是否有 labels 供 legend 显示
                handles, labels = ax.get_legend_handles_labels()
                if handles and labels:
                    ax.legend()
                    
                ax.grid(True, linestyle='--', alpha=0.3)

            self.figure.tight_layout()
            self.canvas.draw()
            
        except Exception as e:
            # 发生错误时，在画布中心显示错误信息
            self.figure.clear()
            ax = self.figure.add_subplot(111)
            ax.text(0.5, 0.5, f"绘图失败:\n{str(e)}", ha='center', va='center', 
                    color='red', fontsize=12, transform=ax.transAxes)
            ax.axis('off')
            self.canvas.draw()

    def _show_message(self, icon_type, title, text):
        """显示适配主题的消息框"""
        msg_box = QMessageBox(icon_type, title, text, QMessageBox.Ok, self)
        if self.theme_mgr:
            msg_box.setStyleSheet(self.theme_mgr.get_qss())
            self.theme_mgr.set_window_dark_mode(msg_box, self.theme_mgr.is_dark)
        return msg_box.exec_()

    def export_chart(self, ext):
        """导出图表为文件"""
        timestamp = time.strftime("%Y%m%d_%H%M%S")
        default_name = f"chart_{self.chart_type.replace(' ', '_')}_{timestamp}.{ext}"
        
        file_filter = "PNG Files (*.png)" if ext == 'png' else "JPEG Files (*.jpg *.jpeg)"
        path, _ = QFileDialog.getSaveFileName(self, "保存图表", default_name, file_filter)
        
        if path:
            try:
                if ext == 'png':
                    self.figure.savefig(path, dpi=300, bbox_inches='tight')
                else:
                    self.figure.savefig(path, dpi=300, quality=95, bbox_inches='tight')
                
                self._show_message(QMessageBox.Information, "成功", f"图表已成功保存至:\n{path}")
            except Exception as e:
                self._show_message(QMessageBox.Critical, "错误", f"保存失败:\n{str(e)}")
