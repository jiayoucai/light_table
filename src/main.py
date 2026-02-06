import sys
import re
import pandas as pd
import numpy as np
import os
import time
import openpyxl  # 显式导入以确保 PyInstaller 打包识别
from PyQt5.QtWidgets import (QApplication, QMainWindow, QMessageBox, 
                             QListWidgetItem, QMenu, QAction, QProgressBar, 
                             QLabel, QProgressDialog, QLineEdit, QAbstractItemView,
                             QToolButton, QStyledItemDelegate, QStyle, QStyleOptionViewItem, QToolTip,
                             QDialog, QVBoxLayout, QHBoxLayout, QPushButton, QFrame, QGraphicsDropShadowEffect,
                             QFileIconProvider)
from PyQt5.QtGui import QColor, QPainter, QHelpEvent, QIcon, QPixmap
from PyQt5.QtCore import Qt, QTimer, QThread, pyqtSignal, QPropertyAnimation, QEasingCurve, QEvent, QFileInfo
from PyQt5 import QtCore
from ui_main import Ui_MainWindow  # 导入界面代码
from file_operate import FileOperate  # 导入文件操作模块
from data_process import DataProcess  # 导入数据处理模块
from table_show import TableShow  # 导入表格展示模块
from backup_manager import BackupManager # 导入备份管理模块
from history_manager import HistoryManager, DataFrameStateCommand # 导入历史管理模块
from search_dialog import SearchDialog # 导入搜索模块
from theme_manager import ThemeManager # 导入主题管理模块

# 全局窗口管理器
_all_windows = []

def create_new_window(file_path=None, file_type=None, is_new_file=False):
    """创建一个新的独立编辑窗口"""
    window = LightTable(file_path=file_path, file_type=file_type, is_new_file=is_new_file)
    window.show()
    # 确保显示后再次应用标题栏深色模式
    window.theme_mgr.set_window_dark_mode(window, window.theme_mgr.is_dark)
    return window

class FilterItemDelegate(QStyledItemDelegate):
    """筛选列表项委托：实现文本截断并在右侧展示统计信息"""
    def __init__(self, theme_mgr, parent=None):
        super().__init__(parent)
        self.theme_mgr = theme_mgr

    def paint(self, painter, option, index):
        stats = index.data(Qt.UserRole + 1)
        
        # 1. 计算统计信息所需的宽度
        stats_width = 0
        if stats:
            font_metrics = painter.fontMetrics()
            # 动态计算统计信息的宽度，预留一些间距
            stats_width = font_metrics.horizontalAdvance(stats) + 15
            
        # 2. 修改绘制区域，为右侧统计信息留出空间
        # 这会自动触发 super().paint 中的文本省略（elide）逻辑
        # 保证文本不会遮挡右侧数值
        original_rect = option.rect
        new_option = QStyleOptionViewItem(option)
        # 为右侧保留 stats_width 宽度的空间
        new_option.rect = original_rect.adjusted(0, 0, -stats_width, 0)
        
        # 3. 绘制默认内容（背景、复选框、根据新区域截断后的文字）
        super().paint(painter, new_option, index)
        
        # 4. 绘制统计信息
        if stats:
            painter.save()
            if self.theme_mgr and self.theme_mgr.is_dark:
                color = QColor("#aaaaaa") # 深色模式浅灰色
            else:
                color = QColor("#666666") # 浅色模式深灰色
            painter.setPen(color)
            
            # 统计信息在原区域的右侧边缘对齐绘制
            stats_rect = original_rect.adjusted(original_rect.width() - stats_width, 0, -5, 0)
            painter.drawText(stats_rect, Qt.AlignRight | Qt.AlignVCenter, stats)
            painter.restore()

    def helpEvent(self, event, view, option, index):
        """鼠标悬停显示完整内容"""
        if event.type() == QEvent.ToolTip:
            text = index.data(Qt.DisplayRole)
            stats = index.data(Qt.UserRole + 1)
            full_content = f"{text}\n统计: {stats}" if stats else text
            QToolTip.showText(event.globalPos(), full_content, view)
            return True
        return super().helpEvent(event, view, option, index)

class FileLoader(QThread):
    """异步文件加载器"""
    progress = pyqtSignal(int)
    finished = pyqtSignal(object, str) # df, error_msg
    
    def __init__(self, file_oper, file_path, file_type):
        super().__init__()
        self.file_oper = file_oper
        self.file_path = file_path
        self.file_type = file_type
        self.is_cancelled = False

    def run(self):
        try:
            def update_progress(p):
                if self.is_cancelled:
                    raise Exception("Operation cancelled by user")
                self.progress.emit(p)
                
            df = self.file_oper.read_file(self.file_path, self.file_type, update_progress)
            self.finished.emit(df, "")
        except Exception as e:
            self.finished.emit(None, str(e))

    def cancel(self):
        self.is_cancelled = True

class FilterWorker(QThread):
    """异步筛选工作器"""
    finished = pyqtSignal(object)
    
    def __init__(self, df, column_filters):
        super().__init__()
        self.df = df
        self.column_filters = column_filters

    def run(self):
        if self.df is None:
            self.finished.emit(None)
            return
            
        temp_df = self.df.copy()
        for c_name, values in self.column_filters.items():
            if c_name not in temp_df.columns: continue
            
            # 处理“(空白)”选项
            has_empty = "(空白)" in values
            non_empty_values = [v for v in values if v != "(空白)"]
            
            mask = None
            
            # 1. 处理普通非空值的筛选
            if non_empty_values:
                if pd.api.types.is_numeric_dtype(temp_df[c_name]):
                    try:
                        num_values = [float(v) for v in non_empty_values]
                        mask = temp_df[c_name].isin(num_values)
                    except:
                        mask = temp_df[c_name].astype(str).isin(non_empty_values)
                else:
                    mask = temp_df[c_name].astype(str).isin(non_empty_values)
            
            # 2. 处理空值筛选：null, nan, "", 或仅包含空白字符
            if has_empty:
                empty_mask = temp_df[c_name].isna() | (temp_df[c_name].astype(str).str.strip() == "")
                if mask is not None:
                    mask = mask | empty_mask
                else:
                    mask = empty_mask
            
            # 应用筛选遮罩
            if mask is not None:
                temp_df = temp_df[mask]
            else:
                # 如果既没有普通值也没有勾选空白（通常不应该发生，除非逻辑错误），返回空
                temp_df = temp_df.iloc[0:0]
        
        self.finished.emit(temp_df)

class LightTable(QMainWindow, Ui_MainWindow):
    def __init__(self, file_path=None, file_type=None, is_new_file=False):
        super().__init__()
        
        # 0. 初始化核心管理器
        self.theme_mgr = ThemeManager()
        self.session_id = f"session_{int(time.time() * 1000)}" # 唯一会话 ID，用于备份隔离
        self._is_new_file_loading = is_new_file # 记录是否是新建文件加载
        
        # 1. 首先初始化所有基础变量和状态（必须在 update_window_title 之前）
        self.original_df = None       # 原始数据
        self.filtered_df = None       # 筛选后的结果
        self.column_filters = {}      # 存储各列的筛选条件 {col_name: [selected_values]}
        self.current_file_path = None # 当前文件路径
        self.current_file_type = None # 当前文件类型
        self.settings = QtCore.QSettings("MyCompany", "LightTable") # 持久化配置
        self.search_history = self.settings.value("search_history", [])
        self.replace_history = self.settings.value("replace_history", [])
        self.search_dialog = None     # 搜索对话框实例
        self.is_modified = False      # 标记内容是否发生实质性修改
        self.is_loading_values = False
        self.current_model = None
        self.active_header_edit = None # 当前活跃的列头编辑器
        self.is_undoing = False        # 标记是否正在执行撤销/重做操作
        self.keep_hidden_selected = True # 筛选策略：保留已选但隐藏项
        
        # 绘图轴选择状态
        self.x_axis_cols = []         # 已选为 X 轴的列名列表
        self.y_axis_cols = []         # 已选为 Y 轴的列名列表

        self.setupUi(self)  # 初始化界面
        
        # 初始化标题和图标
        self.update_window_title()
        
        # 2. 初始化核心管理器
        self.history_mgr = HistoryManager(max_steps=50)
        self.file_oper = FileOperate()
        self.data_process = DataProcess()
        self.table_show = TableShow(self.tableView, self.theme_mgr)
        self.backup_mgr = BackupManager(session_id=self.session_id)
        
        # 加载持久化筛选状态
        self.load_filter_state()
        
        # 设置筛选列表项委托：实现右侧统计信息展示
        self.filter_delegate = FilterItemDelegate(self.theme_mgr, self.list_values)
        self.list_values.setItemDelegate(self.filter_delegate)
        self.list_values.setMouseTracking(True) # 开启鼠标追踪以支持委托中的 ToolTip
        
        # 3. 设置主题和 UI
        self.theme_mgr.theme_changed.connect(self.on_theme_changed)
        self.apply_theme() # 初始应用
        self.init_history_ui()
        self.setup_new_button()  # 初始化“新建”按钮
        
        # 3.1 配置分割器 (Splitter) 初始状态
        # 设置拉伸因子：左侧表格(0)拉伸系数为 1，右侧面板(1)拉伸系数为 0（固定或按比例）
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 0)
        # 设置初始比例：左侧占 75%，右侧占 25%
        self.splitter.setSizes([800, 300])
        # 允许通过拖拽折叠
        self.splitter.setChildrenCollapsible(False)
        # 开启平滑拉伸交互体验
        self.splitter.setHandleWidth(2)
        
        # 4. 初始化状态栏和辅助组件
        self.progress_bar = QProgressBar()
        self.progress_bar.setMaximumWidth(200)
        self.progress_bar.setVisible(False)
        self.statusBar().addPermanentWidget(self.progress_bar)
        
        # 启用右键菜单
        self.tableView.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tableView.horizontalHeader().setContextMenuPolicy(Qt.CustomContextMenu) # 启用表头右键菜单
        
        # 初始化搜索防抖定时器
        self.col_search_timer = QTimer(self)
        self.col_search_timer.setSingleShot(True)
        self.col_search_timer.setInterval(300) # 300ms 防抖
        self.col_search_timer.timeout.connect(self.filter_list_items)
        
        # 配置列搜索框的搜索图标
        search_icon = self.style().standardIcon(QStyle.SP_BrowserReload if self.theme_mgr.is_dark else QStyle.SP_FileDialogContentsView)
        # 更好的方案：使用 QLineEdit 的 Action 功能
        search_action = QAction(self)
        search_action.setIcon(self.style().standardIcon(QStyle.SP_FileDialogContentsView))
        self.txt_col_search.addAction(search_action, QLineEdit.LeadingPosition)
        
        # 绑定事件
        self._bind_events()
        
        # 初始化状态栏
        self.statusBar().showMessage("就绪 - 未打开文件")

        # 检查崩溃恢复
        QTimer.singleShot(500, self.check_recovery)
        
        # 如果提供了初始文件，则加载
        if file_path:
            QTimer.singleShot(100, lambda: self.load_file_path(file_path, file_type))
        
        # 自动备份定时器 (每 1 分钟检查一次)
        self.backup_timer = QTimer(self)
        self.backup_timer.timeout.connect(self.auto_backup)
        self.backup_timer.start(60 * 1000)
        
        # 注册到全局窗口列表
        if self not in _all_windows:
            _all_windows.append(self)

    def _bind_events(self):
        # 0. 初始化窗口菜单（作为工具栏按钮的下拉菜单）
        self.menuBar().hide() # 隐藏空的菜单栏
        self.menu_window = QMenu("窗口", self)
        self.menu_window.aboutToShow.connect(self.update_window_menu)
        
        # 窗口工具按钮
        self.btn_window = QToolButton(self)
        self.btn_window.setText("窗口")
        self.btn_window.setMenu(self.menu_window)
        self.btn_window.setPopupMode(QToolButton.InstantPopup)
        self.btn_window.setFont(self.toolBar.font()) # 确保字体一致
        
        # 查找 action_open 在工具栏中的位置并将“窗口”按钮插入到它之前
        toolbar_actions = self.toolBar.actions()
        for action in toolbar_actions:
            if action == self.action_open:
                self.toolBar.insertWidget(action, self.btn_window)
                break
        else:
            self.toolBar.insertWidget(None, self.btn_window)

        # 文件操作动作定义（保留用于快捷键和工具栏）
        self.action_new_window = QAction("新建窗口", self)
        self.action_new_window.setShortcut("Ctrl+N")
        self.action_new_window.setStatusTip("打开一个新的独立编辑窗口")
        self.action_new_window.triggered.connect(create_new_window)
        self.addAction(self.action_new_window) # 确保快捷键在没有菜单的情况下依然有效
        
        # 窗口导航
        self.action_next_window = QAction("下一个窗口", self)
        self.action_next_window.setShortcut("Ctrl+Tab")
        self.action_next_window.triggered.connect(self.next_window)
        self.addAction(self.action_next_window)
        
        self.action_open.triggered.connect(self.open_file)
        self.action_save.triggered.connect(self.save_file)
        self.action_save_as.triggered.connect(self.save_as_file)
        self.action_exit.triggered.connect(self.close)
        
        # 列选择
        self.cb_col.currentIndexChanged.connect(self.on_column_changed)
        self.tableView.horizontalHeader().sectionClicked.connect(self.on_header_clicked)
        self.tableView.horizontalHeader().sectionDoubleClicked.connect(self.on_header_double_clicked)
        
        # 列筛选相关按钮
        self.btn_select_all.clicked.connect(self.select_all_values)
        self.btn_deselect_all.clicked.connect(self.deselect_all_values)
        self.btn_reset.clicked.connect(self.reset_filter)
        
        # 排序操作
        self.btn_sort_asc.clicked.connect(lambda: self.sort_column(True))
        self.btn_sort_desc.clicked.connect(lambda: self.sort_column(False))
        
        self.action_about.triggered.connect(self.show_about_dialog)
        self.action_theme.triggered.connect(self.theme_mgr.toggle_theme)
        
        self.list_values.itemChanged.connect(self.on_item_changed)
        
        # 列搜索操作
        self.txt_col_search.textChanged.connect(self.on_col_search_changed)
        self.txt_col_search.returnPressed.connect(self.on_col_search_return_pressed)
        
        # 右键菜单
        self.tableView.customContextMenuRequested.connect(self.show_context_menu)
        self.tableView.horizontalHeader().customContextMenuRequested.connect(self.show_header_context_menu)

    def setup_new_button(self):
        """初始化‘新建’按钮及其下拉菜单"""
        # 1. 创建子选项 Action
        self.action_new_csv = QAction("CSV 文件", self)
        self.action_new_csv.setStatusTip("创建一个新的 CSV 表格文件")
        self.action_new_csv.triggered.connect(lambda: self.create_new_file('csv'))
        
        self.action_new_xlsx = QAction("XLSX 文件", self)
        self.action_new_xlsx.setStatusTip("创建一个新的 XLSX 表格文件")
        self.action_new_xlsx.triggered.connect(lambda: self.create_new_file('xlsx'))
        
        # 2. 创建下拉菜单 (用于工具栏)
        new_toolbar_menu = QMenu(self)
        new_toolbar_menu.addAction(self.action_new_csv)
        new_toolbar_menu.addAction(self.action_new_xlsx)
        
        # 3. 在工具栏中添加为 QToolButton
        new_btn = QToolButton(self)
        new_btn.setText("新建")
        new_btn.setMenu(new_toolbar_menu)
        new_btn.setPopupMode(QToolButton.InstantPopup) # 点击立即弹出菜单内容
        
        # 查找 action_open 在工具栏中的位置并插入
        toolbar_actions = self.toolBar.actions()
        for i, action in enumerate(toolbar_actions):
            if action == self.action_open:
                # 插入到“打开”按钮之后
                self.toolBar.insertWidget(toolbar_actions[i+1] if i+1 < len(toolbar_actions) else None, new_btn)
                break
        else:
            self.toolBar.addWidget(new_btn)

    def create_new_file(self, file_type):
        """执行新建文件流程"""
        # 1. 准备默认模板数据
        default_headers = ["ID", "Name", "Date", "Category", "Amount", "Note"]
        # 创建包含一行空数据的 DataFrame，方便用户直接开始编辑
        # 注意：首单元格填充一个空格以确保 XLSX 引擎将其识别为有效行并保留
        data = [[""] * len(default_headers)]
        data[0][0] = " " 
        df = pd.DataFrame(data, columns=default_headers)
        
        # 2. 选择保存路径
        save_path = self.file_oper.select_save_path(file_type)
        if not save_path:
            return # 用户取消
            
        # 3. 验证文件名合法性
        file_dir = os.path.dirname(save_path)
        if not os.path.exists(file_dir):
            try:
                os.makedirs(file_dir)
            except Exception as e:
                self._show_message(QMessageBox.Critical, "错误", f"无法创建目录: {str(e)}")
                return

        # 4. 写入文件
        try:
            success, final_path = self.file_oper.write_file(save_path, df, file_type)
            if success:
                self.statusBar().showMessage(f"已成功创建文件: {final_path}", 5000)
                # 5. 标记正在加载新建文件，以便后续自动进入编辑模式
                self._is_new_file_loading = True
                # 6. 自动打开新创建的文件
                self.load_file_direct(final_path)
        except Exception as e:
            self._show_message(QMessageBox.Critical, "创建失败", str(e))

    def load_file_direct(self, file_path):
        """直接加载文件（跳过选择对话框）"""
        if not file_path or not os.path.exists(file_path): return
        
        file_type = 'xlsx' if file_path.lower().endswith('.xlsx') else 'csv'
        
        # 核心逻辑：如果当前窗口已经有文件，则在新窗口打开
        if self.current_file_path or (self.original_df is not None and not self.original_df.empty):
            create_new_window(file_path, file_type, is_new_file=getattr(self, '_is_new_file_loading', False))
            self._is_new_file_loading = False # 重置当前窗口的状态
        else:
            self.load_file_path(file_path, file_type)

    def auto_backup(self):
        """执行自动备份：仅在检测到修改时触发"""
        if self.original_df is not None and self.current_file_path and self.is_modified:
            # 1. 中央备份（带时间戳和元数据）
            path = self.backup_mgr.create_backup(self.original_df, self.current_file_path)
            
            # 2. 侧边备份（同目录 .bak 文件）
            sidecar_path = self.backup_mgr.update_sidecar_backup(self.original_df, self.current_file_path)
            
            if path:
                msg = f"自动备份完成: {os.path.basename(path)}"
                if sidecar_path:
                    msg += f" | 已更新 .bak"
                self.statusBar().showMessage(msg, 3000)
                # 备份完成后可以不重置 is_modified，因为备份是针对“自上次保存以来”的修改

    def toggle_axis(self, col_name, axis_type):
        """切换列的轴选中状态"""
        if axis_type == 'X':
            if col_name in self.x_axis_cols:
                self.x_axis_cols.remove(col_name)
                self.statusBar().showMessage(f"已移除 X 轴: {col_name}", 2000)
            else:
                self.x_axis_cols.append(col_name)
                self.statusBar().showMessage(f"已添加 X 轴: {col_name}", 2000)
        elif axis_type == 'Y':
            if col_name in self.y_axis_cols:
                self.y_axis_cols.remove(col_name)
                self.statusBar().showMessage(f"已移除 Y 轴: {col_name}", 2000)
            else:
                self.y_axis_cols.append(col_name)
                self.statusBar().showMessage(f"已添加 Y 轴: {col_name}", 2000)

    def create_chart(self, chart_type):
        """创建并显示图表对话框"""
        if self.original_df is None or self.original_df.empty:
            self._show_message(QMessageBox.Warning, "警告", "没有可用的数据进行绘图")
            return
            
        if not self.x_axis_cols and not self.y_axis_cols:
            self._show_message(QMessageBox.Warning, "提示", "请先在表格中右键选择 X 轴或 Y 轴列")
            return

        # 准备数据
        try:
            from plot_dialog import PlotDialog
            # 使用当前筛选后的数据进行绘图，如果没有筛选则用原始数据
            data_to_plot = self.filtered_df if self.filtered_df is not None else self.original_df
            
            self.plot_dialog = PlotDialog(
                data_to_plot, 
                self.x_axis_cols, 
                self.y_axis_cols, 
                chart_type,
                self.theme_mgr,
                self
            )
            self.plot_dialog.exec_()
        except Exception as e:
            import traceback
            traceback.print_exc()
            self._show_message(QMessageBox.Critical, "错误", f"图表生成失败: {str(e)}")

    def _show_message(self, icon_type, title, text, buttons=QMessageBox.Ok, default_button=None):
        """显示统一主题的消息对话框"""
        msg_box = QMessageBox(icon_type, title, text, buttons, self)
        if default_button:
            msg_box.setDefaultButton(default_button)
        
        # 应用主题和标题栏颜色
        msg_box.setStyleSheet(self.theme_mgr.get_qss())
        self.theme_mgr.set_window_dark_mode(msg_box, self.theme_mgr.is_dark)
        
        return msg_box.exec_()

    def check_recovery(self):
        """启动时检查并提示恢复"""
        recovery_info = self.backup_mgr.check_for_recovery()
        if recovery_info:
            info = recovery_info['info']
            reply = self._show_message(
                QMessageBox.Question, "发现未保存的备份",
                f"系统检测到上次程序异常退出，发现以下备份：\n\n"
                f"原文件: {info['original_path'] or '未命名'}\n"
                f"备份时间: {info['timestamp']}\n"
                f"行数: {info['row_count']}\n\n"
                "是否恢复到该状态？",
                QMessageBox.Yes | QMessageBox.No
            )
            
            if reply == QMessageBox.Yes:
                df = self.backup_mgr.load_backup(recovery_info['path'])
                if df is not None:
                    self.original_df = df
                    self.filtered_df = df.copy()
                    self.current_file_path = info['original_path']
                    self.current_file_type = 'csv' # 默认恢复为csv兼容
                    self.current_model = self.table_show.load_data(df)
                    self.setWindowTitle(f"轻量表格分析工具 - [已恢复] {self.current_file_path or '未命名'}")
                    self.statusBar().showMessage("数据已从备份点恢复")
                    
                    # 更新列下拉框
                    self.cb_col.blockSignals(True)
                    self.cb_col.clear()
                    self.cb_col.addItems(df.columns.tolist())
                    self.cb_col.blockSignals(False)
                    if len(df.columns) > 0:
                        self.on_column_changed(0)
                    self.update_status_info()

    def update_window_menu(self):
        """动态更新窗口菜单，列出所有打开的窗口"""
        self.menu_window.clear()
        
        # 1. 全部操作
        action_save_all = QAction("全部保存", self)
        action_save_all.triggered.connect(self.save_all_windows)
        self.menu_window.addAction(action_save_all)
        
        action_close_all = QAction("全部关闭", self)
        action_close_all.triggered.connect(self.close_all_windows)
        self.menu_window.addAction(action_close_all)
        
        self.menu_window.addSeparator()
        
        # 2. 列出每个窗口
        for i, window in enumerate(_all_windows):
            file_name = os.path.basename(window.current_file_path) if window.current_file_path else "未命名"
            # 标记当前窗口
            prefix = "√ " if window == self else "  "
            action = QAction(f"{prefix}{i+1}. {file_name}", self)
            action.triggered.connect(lambda checked, w=window: self.activate_window(w))
            self.menu_window.addAction(action)

    def next_window(self):
        """循环切换到下一个窗口"""
        if len(_all_windows) <= 1: return
        
        try:
            current_idx = _all_windows.index(self)
            next_idx = (current_idx + 1) % len(_all_windows)
            self.activate_window(_all_windows[next_idx])
        except ValueError:
            pass

    def activate_window(self, window):
        """激活并置顶指定窗口"""
        window.showNormal()
        window.activateWindow()
        window.raise_()

    def save_all_windows(self):
        """保存所有已修改的窗口"""
        for window in _all_windows:
            if window.is_modified:
                window.save_file()

    def close_all_windows(self):
        """关闭所有窗口"""
        # 倒序关闭，避免列表变动导致索引问题
        windows_to_close = list(_all_windows)
        for window in reversed(windows_to_close):
            window.close()

    def update_window_title(self):
        """更新窗口标题和图标以显示当前文件"""
        base_title = "LightTable"
        # 1. 确定标题文本
        prefix = "*" if self.is_modified else ""
        
        icon = None
        if hasattr(self, 'current_file_path') and self.current_file_path:
            file_name = os.path.basename(self.current_file_path)
            self.setWindowTitle(f"{prefix}{file_name} - {base_title}")
            
            # 2. 设置美观的系统级文件图标（支持差异化显示）
            icon_provider = QFileIconProvider()
            file_info = QFileInfo(self.current_file_path)
            icon = icon_provider.icon(file_info)
            self.setWindowIcon(icon)
        else:
            if self.is_modified:
                self.setWindowTitle(f"{prefix}未命名 - {base_title}")
            else:
                self.setWindowTitle(base_title)
            # 未打开文件时显示应用默认图标
            icon = self.style().standardIcon(QStyle.SP_FileIcon)
            self.setWindowIcon(icon)
            
        # 同步更新搜索窗口图标
        if hasattr(self, 'search_dialog') and self.search_dialog and icon:
            self.search_dialog.setWindowIcon(icon)

    def apply_theme(self):
        """应用当前主题 QSS 并处理过渡效果"""
        # 简单平滑过渡：淡入效果
        self.setWindowOpacity(0.98)
        
        # 禁用工具栏移动功能，移除左侧手柄竖线
        self.toolBar.setMovable(False)
        
        qss = self.theme_mgr.get_qss()
        
        # 强制覆盖工具栏内边距和间距，实现紧凑设计
        colors = self.theme_mgr.DARK_COLORS if self.theme_mgr.is_dark else self.theme_mgr.LIGHT_COLORS
        qss += f"""
            QToolBar {{
                padding: 0px 4px;
                spacing: 2px;
                border-bottom: 1px solid {colors['--border']};
                background-color: {colors['--bg-main']};
            }}
            QToolBar::handle {{
                width: 0px;
                background: none;
            }}
            QToolButton {{
                margin: 2px 1px;
                padding: 4px 6px;
            }}
        """
        self.setStyleSheet(qss)
        
        # 适配 Windows 标题栏深色模式
        self.theme_mgr.set_window_dark_mode(self, self.theme_mgr.is_dark)
        
        # 如果搜索对话框存在，也更新其标题栏和 QSS
        if self.search_dialog:
            self.search_dialog.setStyleSheet(qss)
            self.theme_mgr.set_window_dark_mode(self.search_dialog, self.theme_mgr.is_dark)
        
        # 如果当前有进度对话框，也更新它
        if hasattr(self, 'progress_dialog') and self.progress_dialog and self.progress_dialog.isVisible():
            self.progress_dialog.setStyleSheet(qss)
            self.theme_mgr.set_window_dark_mode(self.progress_dialog, self.theme_mgr.is_dark)
        
        # 更新窗口菜单样式
        if hasattr(self, 'menu_window') and self.menu_window:
            self.menu_window.setStyleSheet(qss)
        
        # 如果模型已存在，通知其更新颜色
        if self.current_model:
            self.current_model.update_colors()
            self.current_model.layoutChanged.emit()
            
        QTimer.singleShot(100, lambda: self.setWindowOpacity(1.0))

    def on_theme_changed(self, theme_mode):
        """主题切换回调"""
        self.apply_theme()
        
        # 刷新撤销/重做按钮图标
        if hasattr(self, 'action_undo'):
            self.action_undo.setIcon(self.create_history_icon(is_redo=False, is_dark=(theme_mode == "dark")))
            self.action_redo.setIcon(self.create_history_icon(is_redo=True, is_dark=(theme_mode == "dark")))
            
        msg = "深色模式" if theme_mode == "dark" else "浅色模式"
        self.statusBar().showMessage(f"已切换至 {msg}", 2000)

    def create_history_icon(self, is_redo=False, is_dark=False):
        """创建撤销/重做图标 (U型线条箭头样式，按比例缩小 25% 以对齐文字)"""
        from PyQt5.QtGui import QPainterPath, QPen
        
        # 创建 32x32 的高清图标 (逻辑单位 32x32，实际像素 64x64)
        pixmap = QPixmap(64, 64)
        pixmap.setDevicePixelRatio(2.0)
        pixmap.fill(Qt.transparent)
        
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing)
        
        # 颜色适配
        color = QColor("#f0f0f0") if is_dark else QColor("#333333")
        # 调整线宽，从 3.2 缩小至 2.5，以适应更小的尺寸
        pen = QPen(color, 2.5) 
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        painter.setPen(pen)
        
        # 几何参数 (基于 32x32 坐标系，整体尺寸缩小约 25%)
        # R = 5.25 (U型弯曲半径)
        # 垂直居中偏移：将 Y 轴坐标整体下移 1.5 单位，以更好地对齐某些字体基线
        offset_y = 1.5
        top_y = 10.75 + offset_y
        bottom_y = 21.25 + offset_y
        mid_y = 16.0 + offset_y
        r = 5.25
        k = 0.55228 # 贝塞尔曲线常数
        
        # 横向布局：总宽度从 19 缩小至约 14
        left_limit = 9.0
        right_limit = 23.0
        bend_x = 17.75 # 弯曲开始的横坐标 (right_limit - r)
        
        if not is_redo: # Undo (向左 U 型)
            # 1. 绘制 U 型路径
            path = QPainterPath()
            path.moveTo(left_limit, bottom_y)      # 起点 (底端尾部)
            path.lineTo(bend_x, bottom_y)          # 底部直线
            
            # 右侧 180 度弯曲
            path.cubicTo(bend_x + r*k, bottom_y, right_limit, mid_y + r*k, right_limit, mid_y)
            path.cubicTo(right_limit, mid_y - r*k, bend_x + r*k, top_y, bend_x, top_y)
            
            path.lineTo(left_limit, top_y)         # 顶部直线 (指向箭头)
            painter.drawPath(path)
            
            # 2. 绘制箭头头部 (比例同步缩小)
            arrow = QPainterPath()
            arrow_size = 4.0
            arrow.moveTo(left_limit + arrow_size, top_y - arrow_size)
            arrow.lineTo(left_limit, top_y)
            arrow.lineTo(left_limit + arrow_size, top_y + arrow_size)
            painter.drawPath(arrow)
            
        else: # Redo (向右 U 型)
            # 水平翻转逻辑
            bend_x_redo = 32.0 - bend_x # 14.25
            left_limit_redo = 32.0 - right_limit # 9.0
            right_limit_redo = 32.0 - left_limit # 23.0
            
            # 1. 绘制 U 型路径
            path = QPainterPath()
            path.moveTo(right_limit_redo, bottom_y)
            path.lineTo(bend_x_redo, bottom_y)
            
            # 左侧 180 度弯曲
            path.cubicTo(bend_x_redo - r*k, bottom_y, left_limit_redo, mid_y + r*k, left_limit_redo, mid_y)
            path.cubicTo(left_limit_redo, mid_y - r*k, bend_x_redo - r*k, top_y, bend_x_redo, top_y)
            
            path.lineTo(right_limit_redo, top_y)
            painter.drawPath(path)
            
            # 2. 绘制箭头头部
            arrow = QPainterPath()
            arrow_size = 4.0
            arrow.moveTo(right_limit_redo - arrow_size, top_y - arrow_size)
            arrow.lineTo(right_limit_redo, top_y)
            arrow.lineTo(right_limit_redo - arrow_size, top_y + arrow_size)
            painter.drawPath(arrow)
            
        painter.end()
        return QIcon(pixmap)

    def init_history_ui(self):
        """初始化撤销/重做工具栏按钮"""
        is_dark = self.theme_mgr.is_dark
        
        # 创建 Action，使用自定义的曲线箭头图标
        self.action_undo = QAction(self.create_history_icon(is_redo=False, is_dark=is_dark), "撤销", self)
        self.action_undo.setShortcut("Ctrl+Z")
        self.action_undo.setToolTip("撤销上一步操作 (Ctrl+Z)")
        self.action_undo.setEnabled(False)
        self.action_undo.triggered.connect(self.undo)

        self.action_redo = QAction(self.create_history_icon(is_redo=True, is_dark=is_dark), "重做", self)
        self.action_redo.setShortcut("Ctrl+Y")
        self.action_redo.setToolTip("重做上一步操作 (Ctrl+Y)")
        self.action_redo.setEnabled(False)
        self.action_redo.triggered.connect(self.redo)

        # 插入到工具栏中 action_save_as 的后面
        actions = self.toolBar.actions()
        target_index = -1
        for i, action in enumerate(actions):
            if action == self.action_save_as:
                target_index = i
                break
        
        if target_index != -1:
            # 在另存为后面插入
            self.toolBar.insertAction(actions[target_index+1] if target_index+1 < len(actions) else None, self.action_undo)
            self.toolBar.insertAction(actions[target_index+1] if target_index+1 < len(actions) else None, self.action_redo)
        else:
            self.toolBar.addAction(self.action_undo)
            self.toolBar.addAction(self.action_redo)

        # 配置绘图菜单
        self.plot_menu = QMenu(self)
        _translate = QtCore.QCoreApplication.translate
        chart_types = [
            (_translate("MainWindow", "折线图"), "line plot"),
            (_translate("MainWindow", "散点图"), "scatter"),
            (_translate("MainWindow", "条形图/柱状图"), "bar"),
            (_translate("MainWindow", "直方图"), "histogram"),
            (_translate("MainWindow", "饼图"), "pie"),
            (_translate("MainWindow", "箱线图"), "boxplot"),
            (_translate("MainWindow", "面积图"), "area"),
            (_translate("MainWindow", "小提琴图"), "violinplot"),
            (_translate("MainWindow", "误差棒图"), "errorbar"),
            (_translate("MainWindow", "六边形分箱图"), "hexbin")
        ]
        
        for cn_name, en_name in chart_types:
            action = QAction(f"{cn_name} ({en_name})", self)
            action.triggered.connect(lambda checked, t=en_name: self.create_chart(t))
            self.plot_menu.addAction(action)
            
        self.action_plot.setMenu(self.plot_menu)
        # 获取 action 对应的 widget 并设置弹出模式
        # 注意：由于 action 可能是在 setupUi 中添加的，此时可能还没有 widget
        # 我们可以通过设置 ToolButtonPopupMode 来控制
        from PyQt5.QtWidgets import QToolButton
        for widget in self.toolBar.findChildren(QToolButton):
            if widget.defaultAction() == self.action_plot:
                widget.setPopupMode(QToolButton.InstantPopup)
                break

        # 状态指示器
        self.lbl_history_status = QLabel(" 历史: 0/0 ")
        self.lbl_history_status.setStyleSheet("color: gray; font-size: 10px;")
        self.statusBar().addPermanentWidget(self.lbl_history_status)

    def update_history_ui(self):
        """更新撤销重做按钮状态和提示"""
        stats = self.history_mgr.get_stats()
        self.action_undo.setEnabled(stats["undo_count"] > 0)
        self.action_redo.setEnabled(stats["redo_count"] > 0)
        
        # 更新撤销提示信息
        if stats["undo_count"] > 0:
            undo_list = stats["undo_list"][:5] # 显示最近5个
            undo_text = "\n".join([f"· {desc}" for desc in undo_list])
            self.action_undo.setToolTip(f"撤销上一步操作 (Ctrl+Z)\n最近操作:\n{undo_text}")
        else:
            self.action_undo.setToolTip("无撤销操作 (Ctrl+Z)")

        # 更新重做提示信息
        if stats["redo_count"] > 0:
            redo_list = stats["redo_list"][:5]
            redo_text = "\n".join([f"· {desc}" for desc in redo_list])
            self.action_redo.setToolTip(f"重做上一步操作 (Ctrl+Y)\n待重做:\n{redo_text}")
        else:
            self.action_redo.setToolTip("无重做操作 (Ctrl+Y)")
            
        self.lbl_history_status.setText(f" 历史: {stats['undo_count']}/{stats['undo_count']+stats['redo_count']} ")

    def save_to_undo(self, description="修改数据"):
        """保存当前状态到撤销栈"""
        if self.original_df is None or self.is_undoing: return
        
        # 记录修改状态
        if not self.is_modified:
            self.is_modified = True
            self.update_window_title()
        
        # 记录当前的可见索引
        visible_indices = self.filtered_df.index.copy() if self.filtered_df is not None else None
        
        # 创建命令并压入管理器
        # 此时只保存 old_state
        command = DataFrameStateCommand(description, self.original_df.copy(), visible_indices)
        self.history_mgr.push(command)
        
        # 更新 UI
        self.update_history_ui()
        
        # 自动备份逻辑（如果已启用）
        self.auto_backup()

    def update_view_after_undo(self, restored_indices=None):
        """撤销/重做后的视图更新：保持可见性，不重新应用筛选"""
        if self.original_df is None: return
        
        if restored_indices is not None:
            # 尝试使用恢复的索引
            # 过滤掉那些在当前 original_df 中已经不存在的索引（防止越界）
            valid_indices = restored_indices.intersection(self.original_df.index)
            if not valid_indices.empty:
                self.filtered_df = self.original_df.loc[valid_indices].copy()
            else:
                self.filtered_df = self.original_df.copy()
        elif self.filtered_df is not None:
            # 如果没有恢复索引，尝试保持当前的
            valid_indices = self.filtered_df.index.intersection(self.original_df.index)
            if not valid_indices.empty:
                self.filtered_df = self.original_df.loc[valid_indices].copy()
            else:
                self.filtered_df = self.original_df.copy()
        else:
            self.filtered_df = self.original_df.copy()
            
        # 更新模型但不触发 apply_filters
        self.on_filter_finished(self.filtered_df)
        
        # 如果查找对话框开启，同步刷新结果
        if hasattr(self, 'search_dialog') and self.search_dialog:
            self.search_dialog.df = self.original_df # 确保数据源最新
            self.search_dialog.refresh_results()

    def undo(self):
        if self.original_df is None: return
        
        self.is_undoing = True
        try:
            old_state, restored_indices = self.history_mgr.undo(self.original_df)
            if old_state is not None:
                self.original_df = old_state
                if not self.is_modified:
                    self.is_modified = True
                    self.update_window_title()
                
                # 关键：更新视图但不重新应用筛选，保持可见性
                self.update_view_after_undo(restored_indices)
                
                self.update_history_ui()
                self.statusBar().showMessage("已撤销操作", 2000)
            else:
                self.statusBar().showMessage("撤销栈为空", 2000)
        finally:
            self.is_undoing = False

    def redo(self):
        if self.original_df is None: return
        
        self.is_undoing = True
        try:
            new_state, restored_indices = self.history_mgr.redo(self.original_df)
            if new_state is not None:
                self.original_df = new_state
                if not self.is_modified:
                    self.is_modified = True
                    self.update_window_title()
                
                # 关键：更新视图但不重新应用筛选
                self.update_view_after_undo(restored_indices)
                
                self.update_history_ui()
                self.statusBar().showMessage("已重做操作", 2000)
            else:
                self.statusBar().showMessage("重做栈为空", 2000)
        finally:
            self.is_undoing = False

    def show_search_dialog(self):
        """显示搜索对话框"""
        if self.original_df is None:
            self.statusBar().showMessage("请先加载数据", 2000)
            return

        if not self.search_dialog:
            self.search_dialog = SearchDialog(self, self.original_df, self.search_history, self.replace_history, self.theme_mgr)
            self.search_dialog.jump_to.connect(self.jump_to_cell)
            self.search_dialog.highlight_all.connect(self.highlight_search_results)
            self.search_dialog.clear_highlight.connect(self.clear_search_highlights)
            self.search_dialog.replace_one.connect(self.handle_replace_one)
            self.search_dialog.replace_all_signal.connect(self.handle_replace_all)
        else:
            # 更新数据源和列列表
            self.search_dialog.df = self.original_df
            self.search_dialog.refresh_columns()
        
        self.search_dialog.show()
        self.search_dialog.activateWindow()

    def handle_replace_one(self, row, col, old_val, new_val, options):
        """处理单个替换"""
        if self.original_df is None: return
        
        # 保存到撤销栈
        col_name = self.original_df.columns[col]
        self.save_to_undo(f"替换单元格: {old_val} -> {new_val} (列: {col_name})")
        
        # 执行替换
        try:
            from search_dialog import compile_regex
            regex = compile_regex(self.search_dialog.last_search_pattern, options)
            
            val = self.original_df.iloc[row, col]
            val_str = str(val) if not pd.isna(val) else ""
            
            # 使用统一的正则进行替换，支持分组引用
            replaced_val_str = regex.sub(new_val, val_str, count=1)
            
            # 统一使用模型的智能转换逻辑（如果可用）
            if hasattr(self.tableView.model(), '_smart_convert'):
                typed_val = self.tableView.model()._smart_convert(replaced_val_str)
            else:
                # 备用转换逻辑
                if replaced_val_str.strip() == "":
                    typed_val = None
                else:
                    try:
                        if replaced_val_str.lower() in ('true', 'false'):
                            typed_val = replaced_val_str.lower() == 'true'
                        else:
                            typed_val = float(replaced_val_str) if "." in replaced_val_str else int(replaced_val_str)
                    except:
                        typed_val = replaced_val_str
                
            # 检查是否需要转换列类型
            if not pd.api.types.is_object_dtype(self.original_df[col_name]):
                if typed_val is not None and not isinstance(typed_val, (int, float)):
                     self.original_df[col_name] = self.original_df[col_name].astype(object)
            
            self.original_df.iloc[row, col] = typed_val
            if not self.is_modified:
                self.is_modified = True
                self.update_window_title()
            
            # 更新视图
            self.update_view_after_undo()
            
            # 状态栏反馈
            display_val = "空" if typed_val is None or typed_val == "" else typed_val
            self.statusBar().showMessage(f"已替换: {old_val} -> {display_val}", 2000)
            
            # 注意：不再在这里调用 go_next()，由 SearchDialog 内部控制跳转
        except Exception as e:
            self._show_message(QMessageBox.Critical, "替换失败", f"无法替换数据: {e}")

    def handle_replace_all(self, pattern, replace_text, options):
        """处理全部替换"""
        if self.original_df is None: return
        
        column_name = options.get('column_name')
        undo_msg = f"全部替换: {pattern} -> {replace_text}"
        if column_name:
            undo_msg += f" (仅限列: {column_name})"
            
        self.save_to_undo(undo_msg)
        
        try:
            from search_dialog import compile_regex
            regex = compile_regex(pattern, options)
            
            # 执行替换
            count = 0
            
            def do_replace(val):
                nonlocal count
                if pd.isna(val):
                    return val
                val_str = str(val)
                if regex.search(val_str):
                    # 使用统一正则替换，支持分组引用
                    new_val_str, n = regex.subn(replace_text, val_str)
                    if n > 0:
                        count += n
                        # 统一使用模型的智能转换逻辑
                        if hasattr(self.tableView.model(), '_smart_convert'):
                            return self.tableView.model()._smart_convert(new_val_str)
                        return new_val_str
                return val

            # 执行替换 (Pandas 向量化/map 优化)
            if column_name:
                if column_name in self.original_df.columns:
                    self.original_df[column_name] = self.original_df[column_name].map(do_replace)
                else:
                    raise ValueError(f"列 '{column_name}' 不存在")
            else:
                # 对所有非辅助列执行
                for col in self.original_df.columns:
                    if col == "_raw_index_": continue
                    self.original_df[col] = self.original_df[col].map(do_replace)
                
            if not self.is_modified:
                self.is_modified = True
                self.update_window_title()
            
            # 更新视图
            self.update_view_after_undo()
            
            # 重新触发搜索以更新结果列表
            self.search_dialog.start_search()
            
            self._show_message(QMessageBox.Information, "替换完成", f"已完成全部替换，共替换 {count} 处。")
            self.statusBar().showMessage(f"全部替换完成，共 {count} 处", 3000)
            
        except Exception as e:
            self._show_message(QMessageBox.Critical, "替换失败", f"全部替换过程中出错: {e}")

    def highlight_search_results(self, results):
        """高亮显示搜索结果"""
        if self.current_model is None: return
        
        display_results = []
        # 处理筛选映射
        if self.filtered_df is not None:
            for row, col in results:
                try:
                    real_index = self.original_df.index[row]
                    if real_index in self.filtered_df.index:
                        display_row = self.filtered_df.index.get_loc(real_index)
                        display_results.append((display_row, col))
                except:
                    continue
        else:
            display_results = results
            
        self.current_model.setHighlights(display_results)
        self.statusBar().showMessage(f"已高亮 {len(display_results)} 个可见结果", 3000)

    def clear_search_highlights(self):
        """清除搜索高亮"""
        if self.current_model:
            self.current_model.clearHighlights()
            self.current_model.clearActiveCell()
            self.statusBar().showMessage("已清除所有高亮", 2000)

    def smooth_scroll_to(self, index):
        """实现平滑滚动到指定索引，避免瞬跳"""
        v_bar = self.tableView.verticalScrollBar()
        h_bar = self.tableView.horizontalScrollBar()
        
        # 1. 记录当前位置
        current_v = v_bar.value()
        current_h = h_bar.value()
        
        # 2. 计算目标位置 (scrollTo 会同步更新 scrollbar value)
        self.tableView.scrollTo(index, QAbstractItemView.PositionAtCenter)
        target_v = v_bar.value()
        target_h = h_bar.value()
        
        # 3. 立即恢复原位，准备动画
        v_bar.setValue(current_v)
        h_bar.setValue(current_h)
        
        # 4. 如果位置没变，无需动画
        if current_v == target_v and current_h == target_h:
            return

        # 5. 垂直滚动动画
        self.v_anim = QPropertyAnimation(v_bar, b"value")
        self.v_anim.setDuration(300) 
        self.v_anim.setStartValue(current_v)
        self.v_anim.setEndValue(target_v)
        self.v_anim.setEasingCurve(QEasingCurve.OutCubic)
        
        # 6. 水平滚动动画
        self.h_anim = QPropertyAnimation(h_bar, b"value")
        self.h_anim.setDuration(300)
        self.h_anim.setStartValue(current_h)
        self.h_anim.setEndValue(target_h)
        self.h_anim.setEasingCurve(QEasingCurve.OutCubic)
        
        self.v_anim.start()
        self.h_anim.start()

    def jump_to_cell(self, row, col):
        """跳转到指定单元格并高亮"""
        # 如果当前有筛选，需要处理行号映射
        if self.filtered_df is not None:
            try:
                # 检查原始行索引是否在当前显示中
                real_index = self.original_df.index[row]
                if real_index in self.filtered_df.index:
                    display_row = self.filtered_df.index.get_loc(real_index)
                else:
                    self.statusBar().showMessage(f"该单元格在当前筛选结果中不可见 (原始行: {row+1})", 3000)
                    return
            except:
                self.statusBar().showMessage("无法定位单元格", 2000)
                return
        else:
            display_row = row

        # 滚动并选中
        index = self.current_model.index(display_row, col)
        self.smooth_scroll_to(index)
        
        # 禁用信号同步，避免循环
        self.tableView.selectionModel().blockSignals(True)
        self.tableView.setCurrentIndex(index)
        self.tableView.selectionModel().blockSignals(False)
        
        # 视觉高亮 (当前项常驻高亮，其他项通过 flash 反馈)
        self.flash_cell(display_row, col)
        self.statusBar().showMessage(f"已跳转到 第 {row+1} 行, 第 {col+1} 列", 2000)

    def on_table_selection_changed(self, current, previous):
        """表格选中项变化时，同步更新搜索对话框的选中项"""
        if not self.search_dialog or not current.isValid():
            return
            
        display_row = current.row()
        col = current.column()
        
        # 映射回原始行索引
        if self.filtered_df is not None:
            try:
                real_index = self.filtered_df.index[display_row]
                # 获取该索引在 original_df 中的位置
                original_row = self.original_df.index.get_loc(real_index)
            except:
                return
        else:
            original_row = display_row
            
        # 同步到搜索对话框
        self.search_dialog.sync_selection(original_row, col)

    def eventFilter(self, source, event):
         """事件过滤器：处理列头编辑器的特殊按键"""
         if source == self.active_header_edit and event.type() == event.KeyPress:
             if event.key() == Qt.Key_Escape:
                 self._is_finishing_header_edit = True # 标记为正在结束，防止触发 finish_edit 逻辑
                 self.active_header_edit.deleteLater()
                 self.active_header_edit = None
                 return True
         return super().eventFilter(source, event)

    def keyPressEvent(self, event):
        """支持快捷键"""
        if event.modifiers() & Qt.ControlModifier:
            if event.key() == Qt.Key_Z:
                self.undo()
            elif event.key() == Qt.Key_Y:
                self.redo()
            elif event.key() == Qt.Key_F:
                self.show_search_dialog()
            elif event.key() == Qt.Key_F3:
                if self.search_dialog:
                    if event.modifiers() & Qt.ShiftModifier:
                        self.search_dialog.go_prev()
                    else:
                        self.search_dialog.go_next()
            elif event.key() == Qt.Key_S:
                self.save_file()
        super().keyPressEvent(event)

    def show_context_menu(self, pos):
        """显示右键菜单"""
        if self.original_df is None: return
        
        index = self.tableView.indexAt(pos)
        row = index.row() if index.isValid() else -1
        col = index.column() if index.isValid() else -1
        
        selection_model = self.tableView.selectionModel()
        selected_indexes = selection_model.selectedIndexes()
        
        # 获取选中的行和列
        selected_rows = sorted(list(set(idx.row() for idx in selected_indexes)))
        selected_cols = sorted(list(set(idx.column() for idx in selected_indexes)))
        
        menu = QMenu(self)
        
        # 行操作
        row_actions = menu.addMenu("行操作")
        add_row_above = QAction("在上方插入行", self)
        add_row_below = QAction("在下方插入行", self)
        
        if len(selected_rows) > 1:
            del_row_text = f"删除选中的 {len(selected_rows)} 行"
        else:
            del_row_text = "删除当前行"
        del_row = QAction(del_row_text, self)
        
        row_actions.addAction(add_row_above)
        row_actions.addAction(add_row_below)
        row_actions.addAction(del_row)
        
        # 列操作
        col_actions = menu.addMenu("列操作")
        add_col_left = QAction("在左侧插入列", self)
        add_col_right = QAction("在右侧插入列", self)
        
        if len(selected_cols) > 1:
            del_col_text = f"删除选中的 {len(selected_cols)} 列"
        else:
            del_col_text = "删除当前列"
        del_col = QAction(del_col_text, self)
        
        col_actions.addAction(add_col_left)
        col_actions.addAction(add_col_right)
        col_actions.addAction(del_col)
        
        # 绘图坐标轴操作
        menu.addSeparator()
        _translate = QtCore.QCoreApplication.translate
        plot_actions = menu.addMenu(_translate("MainWindow", "绘图坐标轴"))
        
        # 只有点击在有效列上时才显示
        if col != -1:
            col_name = self.original_df.columns[col]
            
            as_x_axis = QAction(_translate("MainWindow", "作为 X 轴"), self)
            as_x_axis.setCheckable(True)
            as_x_axis.setChecked(col_name in self.x_axis_cols)
            as_x_axis.triggered.connect(lambda: self.toggle_axis(col_name, 'X'))
            
            as_y_axis = QAction(_translate("MainWindow", "作为 Y 轴"), self)
            as_y_axis.setCheckable(True)
            as_y_axis.setChecked(col_name in self.y_axis_cols)
            as_y_axis.triggered.connect(lambda: self.toggle_axis(col_name, 'Y'))
            
            plot_actions.addAction(as_x_axis)
            plot_actions.addAction(as_y_axis)
        else:
            plot_actions.setEnabled(False)
        
        # 绑定动作
        add_row_above.triggered.connect(lambda: self.insert_row(row))
        add_row_below.triggered.connect(lambda: self.insert_row(row + 1))
        
        if len(selected_rows) > 1:
            del_row.triggered.connect(lambda: self.delete_selected_rows(selected_rows))
        else:
            del_row.triggered.connect(lambda: self.delete_row(row))
            
        add_col_left.triggered.connect(lambda: self.insert_column(col))
        add_col_right.triggered.connect(lambda: self.insert_column(col + 1))
        
        if len(selected_cols) > 1:
            del_col.triggered.connect(lambda: self.delete_selected_columns(selected_cols))
        else:
            del_col.triggered.connect(lambda: self.delete_column(col))
        
        # 如果点击在空白处且没有选中项，禁用部分功能
        if row == -1 and not selected_indexes:
            del_row.setEnabled(False)
            del_col.setEnabled(False)
            
        menu.exec_(self.tableView.viewport().mapToGlobal(pos))

    def show_header_context_menu(self, pos):
        """显示列头右键菜单"""
        if self.original_df is None: return
        
        # 获取点击的列索引
        col = self.tableView.horizontalHeader().logicalIndexAt(pos)
        if col == -1: return
        
        col_name = self.original_df.columns[col]
        menu = QMenu(self)
        
        # 1. 基本列操作
        rename_action = QAction(f"重命名列: {col_name}", self)
        rename_action.triggered.connect(lambda: self.on_header_double_clicked(col))
        menu.addAction(rename_action)
        
        menu.addSeparator()
        
        # 2. 插入/删除操作
        add_col_left = QAction("在左侧插入列", self)
        add_col_left.triggered.connect(lambda: self.insert_column(col))
        menu.addAction(add_col_left)
        
        add_col_right = QAction("在右侧插入列", self)
        add_col_right.triggered.connect(lambda: self.insert_column(col + 1))
        menu.addAction(add_col_right)
        
        del_col = QAction("删除当前列", self)
        del_col.triggered.connect(lambda: self.delete_column(col))
        menu.addAction(del_col)
        
        menu.addSeparator()
        
        # 3. 绘图坐标轴设置
        _translate = QtCore.QCoreApplication.translate
        plot_actions = menu.addMenu(_translate("MainWindow", "绘图坐标轴"))
        
        as_x_axis = QAction(_translate("MainWindow", "作为 X 轴"), self)
        as_x_axis.setCheckable(True)
        as_x_axis.setChecked(col_name in self.x_axis_cols)
        as_x_axis.triggered.connect(lambda: self.toggle_axis(col_name, 'X'))
        
        as_y_axis = QAction(_translate("MainWindow", "作为 Y 轴"), self)
        as_y_axis.setCheckable(True)
        as_y_axis.setChecked(col_name in self.y_axis_cols)
        as_y_axis.triggered.connect(lambda: self.toggle_axis(col_name, 'Y'))
        
        plot_actions.addAction(as_x_axis)
        plot_actions.addAction(as_y_axis)
        
        # 4. 筛选相关
        menu.addSeparator()
        focus_filter = QAction("在筛选器中选中此列", self)
        focus_filter.triggered.connect(lambda: self.cb_col.setCurrentIndex(col))
        menu.addAction(focus_filter)
        
        menu.exec_(self.tableView.horizontalHeader().mapToGlobal(pos))

    def insert_row(self, row_idx):
        self.save_to_undo("插入行")
        
        # 确定在 original_df 中的真实插入位置
        if row_idx != -1 and self.filtered_df is not None:
            real_insert_idx = self.filtered_df.index[row_idx]
        else:
            real_insert_idx = len(self.original_df)
            row_idx = len(self.filtered_df) if self.filtered_df is not None else 0
        
        # 创建空行
        new_row = pd.DataFrame([[None] * len(self.original_df.columns)], columns=self.original_df.columns)
        
        # 记录插入前的可见索引
        visible_indices = self.filtered_df.index.tolist() if self.filtered_df is not None else []
        
        # 在 original_df 中插入
        df1 = self.original_df.iloc[:real_insert_idx]
        df2 = self.original_df.iloc[real_insert_idx:]
        self.original_df = pd.concat([df1, new_row, df2]).reset_index(drop=True)
        
        # 手动更新可见索引：原先在插入点之后的索引都需要 +1
        new_visible_indices = []
        for idx in visible_indices:
            if idx < real_insert_idx:
                new_visible_indices.append(idx)
            else:
                new_visible_indices.append(idx + 1)
        
        # 新插入的行设为可见，并按顺序插入
        new_visible_indices.append(real_insert_idx)
        new_visible_indices.sort()
        
        # 手动更新 filtered_df 而不重新应用筛选逻辑
        self.filtered_df = self.original_df.loc[new_visible_indices].copy()
        
        # 更新视图模型
        self.on_filter_finished(self.filtered_df)
        
        self.history_mgr.commit(self.original_df, self.filtered_df.index.copy())
        self.flash_cell(row_idx, 0, len(self.original_df.columns))

    def delete_row(self, row_idx):
        if row_idx == -1: return
        self.delete_selected_rows([row_idx])

    def delete_selected_rows(self, row_indices):
        if not row_indices: return
        
        # 检查是否尝试删除所有行
        if len(row_indices) >= len(self.original_df):
            self._show_message(QMessageBox.Warning, "警告", "至少需要保留一行数据")
            return
            
        # 获取要删除的行在原始 DataFrame 中的索引
        real_indices = []
        orig_row_nums = []
        for idx in row_indices:
            try:
                real_idx = self.filtered_df.index[idx]
                real_indices.append(real_idx)
                orig_row_nums.append(self.original_df.index.get_loc(real_idx) + 1)
            except Exception as e:
                print(f"Error mapping row index {idx}: {e}")
                continue

        if not real_indices: return

        # 构建确认消息
        if len(real_indices) == 1:
            msg = f"确定要删除第 {orig_row_nums[0]} 行吗？"
        else:
            # 如果是连续的行，简化显示
            orig_row_nums.sort()
            if len(orig_row_nums) > 5:
                nums_str = f"{orig_row_nums[0]}, {orig_row_nums[1]} ... {orig_row_nums[-1]}"
            else:
                nums_str = ", ".join(map(str, orig_row_nums))
            msg = f"确定要批量删除选中的 {len(real_indices)} 行吗？\n(对应原始行号: {nums_str})"

        reply = self._show_message(QMessageBox.Question, "确认删除", msg, 
                                  QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if reply == QMessageBox.Yes:
            self.save_to_undo(f"批量删除 {len(real_indices)} 行")
            
            # 记录删除前的可见索引（排除掉要删除的）
            remaining_filtered_indices = self.filtered_df.index.difference(real_indices)
            
            # 记录原始索引映射，以便在 reset_index 后能找回剩下的可见行
            self.original_df['__temp_idx__'] = self.original_df.index
            self.original_df = self.original_df.drop(index=real_indices).reset_index(drop=True)
            
            # 手动更新 filtered_df 而不重新应用筛选逻辑
            # 这样即使某些行的数据已修改且不再符合筛选条件，只要它们之前是可见的，现在依然可见
            new_filtered_df = self.original_df[self.original_df['__temp_idx__'].isin(remaining_filtered_indices)].copy()
            self.filtered_df = new_filtered_df.drop(columns=['__temp_idx__'])
            self.original_df.drop(columns=['__temp_idx__'], inplace=True)
            
            # 更新视图模型
            self.on_filter_finished(self.filtered_df)
            
            self.history_mgr.commit(self.original_df, self.filtered_df.index.copy())

    def insert_column(self, col_idx):
        self.save_to_undo("插入列")
        if col_idx == -1: col_idx = len(self.original_df.columns)
        
        # 生成唯一列名
        base_name = "新列"
        count = 1
        new_col_name = f"{base_name}_{count}"
        while new_col_name in self.original_df.columns:
            count += 1
            new_col_name = f"{base_name}_{count}"
            
        # 插入列
        self.original_df.insert(col_idx, new_col_name, None)
        
        # 手动更新 filtered_df 而不重新应用筛选逻辑
        self.filtered_df.insert(col_idx, new_col_name, None)
        
        # 更新视图模型
        self.on_filter_finished(self.filtered_df)
        
        self.history_mgr.commit(self.original_df, self.filtered_df.index.copy())
        
        # 更新列下拉框
        self.cb_col.blockSignals(True)
        self.cb_col.clear()
        self.cb_col.addItems(self.original_df.columns.tolist())
        self.cb_col.blockSignals(False)
        
        self.flash_cell(0, col_idx, 1, len(self.original_df))

    def delete_column(self, col_idx):
        if col_idx == -1: return
        self.delete_selected_columns([col_idx])

    def delete_selected_columns(self, col_indices):
        if not col_indices: return
        
        if len(col_indices) >= len(self.original_df.columns):
            self._show_message(QMessageBox.Warning, "警告", "至少需要保留一列数据")
            return
            
        col_names = [self.original_df.columns[idx] for idx in col_indices]
        
        # 清理已选轴
        for col_name in col_names:
            if col_name in self.x_axis_cols:
                self.x_axis_cols.remove(col_name)
            if col_name in self.y_axis_cols:
                self.y_axis_cols.remove(col_name)

        if len(col_names) == 1:
            msg = f"确定要删除列 '{col_names[0]}' 吗？"
        else:
            names_str = ", ".join(col_names[:5])
            if len(col_names) > 5:
                names_str += f" ... 等 {len(col_names)} 列"
            msg = f"确定要批量删除选中的 {len(col_names)} 列吗？\n(列名: {names_str})"
            
        reply = self._show_message(QMessageBox.Question, "确认删除", msg, 
                                  QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if reply == QMessageBox.Yes:
            self.save_to_undo(f"批量删除 {len(col_names)} 列")
            self.original_df = self.original_df.drop(columns=col_names)
            
            # 清理相关的筛选器
            for col_name in col_names:
                if col_name in self.column_filters:
                    del self.column_filters[col_name]
            
            # 手动更新 filtered_df 而不重新应用筛选逻辑
            self.filtered_df = self.filtered_df.drop(columns=col_names)
            
            # 更新视图模型
            self.on_filter_finished(self.filtered_df)
            
            self.history_mgr.commit(self.original_df, self.filtered_df.index.copy())
            
            # 更新列下拉框
            self.cb_col.blockSignals(True)
            self.cb_col.clear()
            self.cb_col.addItems(self.original_df.columns.tolist())
            self.cb_col.blockSignals(False)

    def flash_cell(self, row, col, width=1, height=1):
        """视觉反馈：设置激活项并执行区域闪烁"""
        if self.current_model is None: return
        
        # 1. 设置当前激活项 (橙色高亮，常驻直到下次跳转)
        self.current_model.setActiveCell(row, col)
        
        # 2. 批量高亮关联区域 (仅对非高亮且非激活的单元格执行闪烁)
        flashed_cells = []
        for r in range(row, row + height):
            for c in range(col, col + width):
                if r < self.current_model.rowCount() and c < self.current_model.columnCount():
                    # 如果单元格不是当前的激活项，且不在搜索高亮中，记录下来准备后续清除
                    if (r, c) != (row, col) and (r, c) not in self.current_model._highlighted_cells:
                        flashed_cells.append((r, c))
                        self.current_model.setHighlight(r, c, True)
        
        # 3. 500ms 后仅清除本次闪烁增加的高亮，保留搜索结果的黄色背景和当前项的橙色背景
        if flashed_cells:
            # 使用 QTimer 以免阻塞主线程，并批量更新
            def clear_flash():
                for r, c in flashed_cells:
                    self.current_model.setHighlight(r, c, False)
            QTimer.singleShot(500, clear_flash)
            
        # 4. 强制刷新当前单元格，确保 Delegate 立即生效
        self.tableView.update(self.current_model.index(row, col))

    def _create_progress_dialog(self, label_text, cancel_text, min_val, max_val, title="请稍候"):
        """创建统一主题的进度对话框"""
        progress = QProgressDialog(label_text, cancel_text, min_val, max_val, self)
        progress.setWindowModality(Qt.WindowModal)
        progress.setMinimumDuration(500)
        progress.setWindowTitle(title)
        
        # 应用主题
        progress.setStyleSheet(self.theme_mgr.get_qss())
        self.theme_mgr.set_window_dark_mode(progress, self.theme_mgr.is_dark)
        
        return progress

    def open_file(self):
        file_path, file_type = self.file_oper.select_file()
        if not file_path: return
        
        # 核心逻辑：如果当前窗口已经有文件，则在新窗口打开
        if self.current_file_path or (self.original_df is not None and not self.original_df.empty):
            create_new_window(file_path, file_type)
        else:
            self.load_file_path(file_path, file_type)

    def load_file_path(self, file_path, file_type=None):
        """加载指定路径的文件"""
        if not file_path: return
        
        # 如果未提供文件类型，则根据后缀名自动推断
        if not file_type:
            file_type = 'xlsx' if file_path.lower().endswith('.xlsx') else 'csv'
        
        file_size_mb = os.path.getsize(file_path) / (1024 * 1024)
        
        # 使用统一方法创建进度对话框
        self.progress_dialog = self._create_progress_dialog("正在加载文件...", "取消", 0, 100)
        
        # 启动异步加载
        self.loader = FileLoader(self.file_oper, file_path, file_type)
        self.loader.progress.connect(self.progress_dialog.setValue)
        self.loader.finished.connect(lambda df, err: self.on_load_finished(df, err, file_path, file_type))
        
        self.progress_dialog.canceled.connect(self.loader.cancel)
        self.loader.start()

    def on_load_finished(self, df, err, file_path, file_type):
        if hasattr(self, 'progress_dialog'):
            self.progress_dialog.close()
        
        self.progress_bar.setVisible(False)
            
        if err:
            if "cancelled" not in err.lower():
                self._show_message(QMessageBox.Critical, "错误", f"文件读取失败：{err}")
            self.statusBar().showMessage("加载已取消或失败")
            return
            
        # 内存降级策略：如果行数过多，提示进入轻量模式
        if len(df) > 500000:
            self._show_message(QMessageBox.Information, "轻量模式", "数据行数超过50万，已自动启用渲染优化模式。")
            
        # 为数据添加原始顺序索引，用于恢复排序前的状态
        df['_raw_index_'] = range(len(df))
        
        self.original_df = df
        self.filtered_df = df.copy()
        self.column_filters = {}
        
        # 记录排序状态
        self.current_sort = {"column": None, "ascending": None}
        
        # 刷新搜索对话框的数据源
        if self.search_dialog:
            self.search_dialog.df = df
            
        self.history_mgr.clear()
        self.update_history_ui()
        self.current_file_path = file_path
        self.current_file_type = file_type
        self.is_modified = False # 刚加载时未修改
        
        # 渲染性能优化：在加载大数据前关闭排序等可能导致卡顿的功能
        self.tableView.setSortingEnabled(False)
        self.current_model = self.table_show.load_data(df)
        
        # 监听单元格编辑引起的修改
        self.current_model.dataChanged.connect(self.on_data_changed)
        self.current_model.dataAboutToBeChanged.connect(self.save_to_undo)
        
        # 绑定选择变更信号：用于同步搜索框选中项
        self.tableView.selectionModel().currentChanged.connect(self.on_table_selection_changed)
        
        # 更新界面标题和图标
        self.update_window_title()
        
        # 更新列下拉框
        self.cb_col.blockSignals(True)
        self.cb_col.clear()
        self.cb_col.addItems(df.columns.tolist())
        self.cb_col.blockSignals(False)
        
        if len(df.columns) > 0:
            self.on_column_changed(0)
            
        self.update_status_info()
        self.statusBar().showMessage(f"加载完成: {len(df)} 行", 5000)

        # 如果是新建文件，自动进入编辑模式
        if getattr(self, '_is_new_file_loading', False):
            self._is_new_file_loading = False
            if len(df) > 0:
                # 确保表格获得焦点
                self.tableView.setFocus()
                # 选中第一个单元格
                first_index = self.current_model.index(0, 0)
                self.tableView.setCurrentIndex(first_index)
                # 开启编辑状态
                QTimer.singleShot(100, lambda: self.tableView.edit(first_index))

    def on_data_changed(self, topLeft, bottomRight, roles):
        """单元格数据变动时的回调"""
        if self.is_undoing: return
        
        if Qt.EditRole in roles:
            if not self.is_modified:
                self.is_modified = True
                self.update_window_title()
            
            # 数据同步
            # 它们的索引（Index）是保持一致的。我们可以利用这一点进行同步。
            row = topLeft.row()
            col = topLeft.column()
            
            # 获取当前模型中的值（已经是修改后的）
            new_val = self.current_model.data(topLeft, Qt.EditRole)
            
            # 找到原始数据中的对应位置
            # self.filtered_df.index[row] 对应 original_df 的索引
            real_index = self.filtered_df.index[row]
            col_name = self.filtered_df.columns[col]
            
            # 同步回原始数据
            try:
                # 尝试保持数据类型一致
                original_val = self.original_df.at[real_index, col_name]
                if pd.api.types.is_numeric_dtype(type(original_val)):
                    self.original_df.at[real_index, col_name] = type(original_val)(new_val)
                else:
                    self.original_df.at[real_index, col_name] = new_val
            except Exception as e:
                print(f"数据同步失败: {e}")
                self.original_df.at[real_index, col_name] = new_val
            
            self.history_mgr.commit(self.original_df, self.filtered_df.index.copy() if self.filtered_df is not None else None)
            was_modified = self.is_modified
            if not self.is_modified:
                self.is_modified = True
                self.update_window_title()
            self.statusBar().showMessage("检测到数据修改，将在 5 秒内自动备份", 3000)
            
            # 如果是首次修改，缩短备份时间
            if not was_modified:
                QTimer.singleShot(5000, self.auto_backup)
            else:
                # 如果已经修改过，也建议在 1 分钟内备份
                pass
            
            # 如果查找对话框开启，同步刷新结果
            if hasattr(self, 'search_dialog') and self.search_dialog:
                self.search_dialog.df = self.original_df # 确保数据源最新
                self.search_dialog.refresh_results()

    def on_header_double_clicked(self, index):
        """列标题双击事件：开启编辑模式"""
        if self.original_df is None: return
        
        # 如果已有编辑器正在运行，先关闭它
        if self.active_header_edit:
            self.active_header_edit.deleteLater()
            
        header = self.tableView.horizontalHeader()
        # 将位置转换为相对于 tableView 的坐标
        section_pos = header.sectionViewportPosition(index)
        section_width = header.sectionSize(index)
        section_height = header.height()
        
        # 创建编辑框，父组件设为 header 以便显示在最上层
        edit = QLineEdit(header)
        edit.setText(self.original_df.columns[index])
        edit.setGeometry(section_pos, 0, section_width, section_height)
        edit.show()
        edit.setFocus()
        edit.selectAll()
        
        # 视觉反馈：根据主题设置样式
        if self.theme_mgr.is_dark:
            edit.setStyleSheet(f"QLineEdit {{ border: 2px solid #3498db; background: #2d2d2d; color: white; font-weight: bold; }}")
        else:
            edit.setStyleSheet(f"QLineEdit {{ border: 2px solid #3498db; background: white; color: black; font-weight: bold; }}")
        
        # 标志位防止重复触发 finish_edit
        self._is_finishing_header_edit = False

        # 确认编辑
        def finish_edit():
            if self._is_finishing_header_edit: return
            self._is_finishing_header_edit = True
            
            new_name = edit.text().strip()
            if new_name and new_name != self.original_df.columns[index]:
                self.rename_column(index, new_name)
            
            edit.deleteLater()
            self.active_header_edit = None
            
        edit.editingFinished.connect(finish_edit)
        edit.returnPressed.connect(finish_edit)
        edit.installEventFilter(self) 
        
        self.active_header_edit = edit

    def rename_column(self, index, new_name):
        """执行列名重命名逻辑"""
        old_name = self.original_df.columns[index]
        
        # 校验：重名检查
        if new_name in self.original_df.columns:
            self._show_message(QMessageBox.Warning, "警告", f"列名 '{new_name}' 已存在")
            return
            
        self.save_to_undo(f"重命名列: {old_name} -> {new_name}")
        
        # 1. 更新 DataFrame
        self.original_df.rename(columns={old_name: new_name}, inplace=True)
        self.filtered_df.rename(columns={old_name: new_name}, inplace=True)
        
        # 2. 更新筛选器状态
        if old_name in self.column_filters:
            self.column_filters[new_name] = self.column_filters.pop(old_name)
            
        # 3. 更新 UI 组件
        self.cb_col.blockSignals(True)
        self.cb_col.setItemText(index, new_name)
        self.cb_col.blockSignals(False)
        
        # 如果当前正在查看该列的筛选器，刷新筛选列表
        if self.cb_col.currentIndex() == index:
            self.on_column_changed(index)
        
        # 4. 刷新模型
        self.current_model.layoutChanged.emit()
        self.tableView.horizontalHeader().viewport().update()
        
        self.history_mgr.commit(self.original_df, self.filtered_df.index.copy() if self.filtered_df is not None else None)
        if not self.is_modified:
            self.is_modified = True
            self.update_window_title()
        self.statusBar().showMessage(f"列 '{old_name}' 已重命名为 '{new_name}'", 3000)
        self.update_status_info()
        
        # 触发快速备份
        QTimer.singleShot(5000, self.auto_backup)

    def on_header_clicked(self, index):
        self.cb_col.setCurrentIndex(index)

    def on_column_changed(self, index):
        if self.original_df is None or index == -1: 
            self.btn_sort_asc.setEnabled(False)
            self.btn_sort_desc.setEnabled(False)
            return
        
        # 启用排序按钮
        self.btn_sort_asc.setEnabled(True)
        self.btn_sort_desc.setEnabled(True)
        # 重置排序指示器
        self.update_sort_indicators(None)
        
        # 切换列时清空搜索框
        self.txt_col_search.blockSignals(True)
        self.txt_col_search.clear()
        self.txt_col_search.blockSignals(False)
        
        col_name = self.cb_col.currentText()
        self.load_unique_values(col_name)

    def load_unique_values(self, col_name):
        self.is_loading_values = True
        self.list_values.setUpdatesEnabled(False) # 批量更新时禁用刷新，优化性能
        self.list_values.clear()
        
        # 设置性能优化参数，针对大数据集模拟虚拟滚动效果
        self.list_values.setUniformItemSizes(True) 
        
        # 1. 统计数据分布情况（核心指标计算）
        series = self.original_df[col_name]
        total_rows = len(series)
        if total_rows == 0:
            self.is_loading_values = False
            return
            
        # 识别空值（null, nan, "", 或仅空白字符）
        is_empty_mask = series.isna() | (series.astype(str).str.strip() == "")
        actual_empty_count = is_empty_mask.sum()
        has_actual_empty = actual_empty_count > 0
        
        # 统计非空枚举值的频次
        non_empty_series = series.dropna().astype(str)
        non_empty_series = non_empty_series[non_empty_series.str.strip() != ""]
        counts = non_empty_series.value_counts()
        unique_values = sorted(counts.index.tolist())
        
        # 2. 确定当前选中的值
        if col_name not in self.column_filters:
            selected_values = unique_values.copy()
            if has_actual_empty:
                selected_values.append("(空白)")
        else:
            selected_values = self.column_filters.get(col_name, [])
        
        # 3. 添加“(空白)”选项到顶部（如果存在）
        if has_actual_empty:
            percent = (actual_empty_count * 100 / total_rows)
            # 格式化统计信息字符串，精确到小数点后三位
            stats_str = f"({actual_empty_count}) {percent:.3f}%"
            
            item = QListWidgetItem("(空白)")
            item.setData(Qt.UserRole + 1, stats_str) # 存储供 Delegate 绘制的统计数据
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            state = Qt.Checked if "(空白)" in selected_values else Qt.Unchecked
            item.setCheckState(state)
            self.list_values.addItem(item)
            
        # 4. 添加普通枚举值
        for val in unique_values:
            count = counts.get(val, 0)
            percent = (count * 100 / total_rows)
            stats_str = f"({count}) {percent:.3f}%"
            
            item = QListWidgetItem(str(val))
            item.setData(Qt.UserRole + 1, stats_str) # 存储供 Delegate 绘制的统计数据
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            state = Qt.Checked if str(val) in selected_values else Qt.Unchecked
            item.setCheckState(state)
            self.list_values.addItem(item)
            
        self.list_values.setUpdatesEnabled(True) # 恢复刷新
        self.is_loading_values = False
        self.update_status_info()

    def select_all_values(self):
        self.is_loading_values = True
        for i in range(self.list_values.count()):
            item = self.list_values.item(i)
            if not item.isHidden():
                item.setCheckState(Qt.Checked)
        self.is_loading_values = False
        self.apply_filters()
        self.save_filter_state() # 状态持久化

    def deselect_all_values(self):
        self.is_loading_values = True
        for i in range(self.list_values.count()):
            item = self.list_values.item(i)
            if not item.isHidden():
                item.setCheckState(Qt.Unchecked)
        self.is_loading_values = False
        self.apply_filters()

    def on_item_changed(self, item):
        if self.is_loading_values: return
        self.apply_filters()

    def on_col_search_changed(self, text):
        """搜索框内容变化，触发防抖计时器"""
        self.col_search_timer.start()

    def on_col_search_return_pressed(self):
        """回车直接触发搜索"""
        self.col_search_timer.stop()
        self.filter_list_items()

    def filter_list_items(self):
        """根据搜索关键词过滤列表项，并同步更新数据筛选结果"""
        search_text = self.txt_col_search.text().strip().lower()
        keywords = search_text.split() # 支持多关键词空格分隔
        
        # 1. 更新列表项可见性
        for i in range(self.list_values.count()):
            item = self.list_values.item(i)
            if not keywords:
                item.setHidden(False)
            else:
                item_text = item.text().lower()
                # 模糊匹配：所有关键词都必须在项文本中出现
                match = all(kw in item_text for kw in keywords)
                item.setHidden(not match)
        
        # 2. 实时同步更新单元格数据
        # 触发 apply_filters，它会根据当前的列表状态（可见性+勾选）更新 DataFrame
        self.apply_filters()

    def save_filter_state(self):
        """持久化筛选状态到本地配置"""
        import json
        try:
            # 序列化筛选条件
            filter_json = json.dumps(self.column_filters)
            self.settings.setValue("column_filters", filter_json)
            self.settings.setValue("keep_hidden_selected", self.keep_hidden_selected)
            self.settings.sync()
        except Exception as e:
            print(f"DEBUG: Failed to save filter state: {e}")

    def load_filter_state(self):
        """从本地配置加载筛选状态"""
        import json
        try:
            filter_json = self.settings.value("column_filters", "{}")
            self.column_filters = json.loads(filter_json)
            self.keep_hidden_selected = self.settings.value("keep_hidden_selected", True, type=bool)
        except Exception as e:
            print(f"DEBUG: Failed to load filter state: {e}")
            self.column_filters = {}

    def apply_filters(self, async_mode=True):
        if self.original_df is None: return
        
        # 同步当前列的筛选状态
        col_name = self.cb_col.currentText()
        if col_name and col_name in self.original_df.columns:
            selected = []
            visible_checked = []
            
            for i in range(self.list_values.count()):
                item = self.list_values.item(i)
                if item.checkState() == Qt.Checked:
                    if not item.isHidden():
                        visible_checked.append(item.text())
                    selected.append(item.text())
            
            # 根据策略决定最终应用的筛选值
            # 如果不保留隐藏项，则只应用可见且选中的值
            final_selected = selected if self.keep_hidden_selected else visible_checked
            
            # 计算总共可选的值数量（包含“(空白)”）
            total_items = self.list_values.count()
            
            # 如果全部选中（且没有被搜索隐藏导致缺失），则移除该列的筛选条件
            if len(final_selected) == total_items:
                if col_name in self.column_filters:
                    del self.column_filters[col_name]
            else:
                self.column_filters[col_name] = final_selected

        # 再次检查 column_filters 中的列是否存在（防止删列后残留）
        existing_filters = {}
        for col, vals in self.column_filters.items():
            if col in self.original_df.columns:
                existing_filters[col] = vals
        self.column_filters = existing_filters

        if not async_mode:
            # 同步模式（用于测试）
            # 模拟 worker 运行
            temp_df = self.original_df.copy()
            for c_name, values in self.column_filters.items():
                if c_name not in temp_df.columns: continue
                
                # 处理“(空白)”选项
                has_empty = "(空白)" in values
                non_empty_values = [v for v in values if v != "(空白)"]
                
                mask = None
                
                # 1. 处理普通非空值的筛选
                if non_empty_values:
                    if pd.api.types.is_numeric_dtype(temp_df[c_name]):
                        try:
                            num_vals = [float(v) for v in non_empty_values]
                            mask = temp_df[c_name].isin(num_vals)
                        except:
                            mask = temp_df[c_name].astype(str).isin(non_empty_values)
                    else:
                        mask = temp_df[c_name].astype(str).isin(non_empty_values)
                
                # 2. 处理空值筛选
                if has_empty:
                    empty_mask = temp_df[c_name].isna() | (temp_df[c_name].astype(str).str.strip() == "")
                    if mask is not None:
                        mask = mask | empty_mask
                    else:
                        mask = empty_mask
                
                # 应用筛选
                if mask is not None:
                    temp_df = temp_df[mask]
                else:
                    temp_df = temp_df.iloc[0:0]
                    
            self.on_filter_finished(temp_df)
            return

        # 启动异步筛选
        self.statusBar().showMessage("正在筛选数据...")
        self.filter_worker = FilterWorker(self.original_df, self.column_filters)
        self.filter_worker.finished.connect(self.on_filter_finished)
        self.filter_worker.start()
        self.save_filter_state() # 每次筛选后保存状态

    def on_filter_finished(self, filtered_df):
        if filtered_df is not None:
            self.filtered_df = filtered_df
            self.current_model = self.table_show.load_data(self.filtered_df)
            # 重新绑定数据变动监听，因为加载新数据会创建新模型
            self.current_model.dataChanged.connect(self.on_data_changed)
            self.current_model.dataAboutToBeChanged.connect(self.save_to_undo)
            # 重新绑定选择监听
            self.tableView.selectionModel().currentChanged.connect(self.on_table_selection_changed)
        self.update_status_info()
        self.statusBar().showMessage("筛选完成", 3000)

    def reset_filter(self):
        """一键重置所有筛选状态，恢复原始数据顺序，重置 UI 状态"""
        if self.original_df is None: return
        
        # 1. 恢复原始数据顺序
        if '_raw_index_' in self.original_df.columns:
            self.original_df.sort_values(by='_raw_index_', ascending=True, inplace=True, kind='mergesort')
            if self.filtered_df is not None:
                self.filtered_df.sort_values(by='_raw_index_', ascending=True, inplace=True, kind='mergesort')
        
        # 2. 清空搜索框
        self.txt_col_search.blockSignals(True)
        self.txt_col_search.clear()
        self.txt_col_search.blockSignals(False)
        
        # 3. 清空逻辑状态
        self.column_filters = {}
        self.current_sort = {"column": None, "ascending": None}
        
        # 4. 刷新 UI 和数据
        self.apply_filters()
        self.on_column_changed(self.cb_col.currentIndex())
        self.save_filter_state() # 同步清理持久化配置
        
        # 5. 重置排序指示器
        self.update_sort_indicators(None)
        
        # 6. 滚动至顶部
        self.tableView.scrollToTop()
        
        self.statusBar().showMessage("已重置所有筛选及排序状态", 3000)

    def sort_column(self, ascending):
        """对当前选择列进行排序"""
        if self.original_df is None: return
        
        col_name = self.cb_col.currentText()
        if not col_name: return
        
        row_count = len(self.original_df)
        show_progress = row_count > 1000
        
        if show_progress:
            progress = QProgressDialog("正在排序数据...", None, 0, 0, self)
            progress.setWindowModality(Qt.WindowModal)
            progress.setWindowTitle("处理中")
            # 应用当前主题 QSS
            progress.setStyleSheet(self.theme_mgr.get_qss())
            progress.show()
            QtCore.QCoreApplication.processEvents()
            
        try:
            self.save_to_undo(f"排序列: {col_name} ({'升序' if ascending else '降序'})")
            
            # 记录排序状态
            self.current_sort = {"column": col_name, "ascending": ascending}
            
            # 1. 对 original_df 进行排序
            # 使用 mergesort 以保持稳定性
            self.original_df.sort_values(by=col_name, ascending=ascending, inplace=True, kind='mergesort')
            # 更新行号：重置索引
            self.original_df.reset_index(drop=True, inplace=True)
            
            # 2. 如果有筛选，也对 filtered_df 进行排序并重置索引
            if self.filtered_df is not None:
                self.filtered_df.sort_values(by=col_name, ascending=ascending, inplace=True, kind='mergesort')
                self.filtered_df.reset_index(drop=True, inplace=True)
            
            # 3. 更新视图
            display_df = self.filtered_df if self.filtered_df is not None else self.original_df
            self.current_model = self.table_show.load_data(display_df)
            
            # 重新绑定信号（因为 load_data 创建了新模型）
            self.current_model.dataChanged.connect(self.on_data_changed)
            self.current_model.dataAboutToBeChanged.connect(self.save_to_undo)
            self.tableView.selectionModel().currentChanged.connect(self.on_table_selection_changed)
            
            # 4. 视觉反馈
            self.update_sort_indicators(ascending)
            
            # 5. 滚动至顶部
            self.tableView.scrollToTop()
            
            # 6. 更新状态栏信息
            self.update_status_info()
            self.statusBar().showMessage(f"已按 {col_name} {'升序' if ascending else '降序'}排列", 3000)
            
            # 7. 提交历史记录
            self.history_mgr.commit(self.original_df, self.filtered_df.index.copy() if self.filtered_df is not None else None)
            
        except Exception as e:
            self._show_message(QtWidgets.QMessageBox.Warning, "排序错误", f"排序失败: {str(e)}")
        finally:
            if show_progress:
                progress.close()

    def update_sort_indicators(self, ascending):
        """更新排序按钮的视觉状态，包含动画反馈"""
        # 获取主题颜色
        colors = self.theme_mgr.DARK_COLORS if self.theme_mgr.is_dark else self.theme_mgr.LIGHT_COLORS
        
        # 定义基础样式
        # 增加文字自适应感：使用 pt 而不是 px，并设置合适的行高
        base_font_size = "9pt"
        # 确保文字居中且不换行
        common_style = f"font-size: {base_font_size}; border-radius: 4px; padding: 2px 6px; min-width: 60px; text-align: center;"
        active_style = f"QPushButton {{ background-color: {colors['--active-bg']}; color: white; font-weight: bold; {common_style} }}"
        normal_style = f"QPushButton {{ background-color: {colors['--accent']}; color: white; {common_style} }}"
        hover_style = "QPushButton:hover { background-color: " + colors['--accent-hover'] + "; }"
        
        # 清除之前的状态
        self.btn_sort_asc.setText("升序")
        self.btn_sort_desc.setText("降序")
        
        if ascending is True:
            self.btn_sort_asc.setStyleSheet(active_style + hover_style)
            self.btn_sort_asc.setText("升序 ↑")
            self.btn_sort_desc.setStyleSheet(normal_style + hover_style)
            self._animate_button(self.btn_sort_asc)
        elif ascending is False:
            self.btn_sort_desc.setStyleSheet(active_style + hover_style)
            self.btn_sort_desc.setText("降序 ↓")
            self.btn_sort_asc.setStyleSheet(normal_style + hover_style)
            self._animate_button(self.btn_sort_desc)
        else:
            self.btn_sort_asc.setStyleSheet(normal_style + hover_style)
            self.btn_sort_desc.setStyleSheet(normal_style + hover_style)

    def _animate_button(self, button):
        """为按钮添加简单的缩放动画增强反馈"""
        anim = QPropertyAnimation(button, b"geometry")
        anim.setDuration(150)
        curr = button.geometry()
        anim.setStartValue(curr)
        # 微调大小实现“跳动”感
        anim.setKeyValueAt(0.5, curr.adjusted(-2, -2, 2, 2))
        anim.setEndValue(curr)
        anim.setEasingCurve(QEasingCurve.OutQuad)
        anim.start()
        # 保持动画对象防止被回收
        button._anim = anim

    def update_status_info(self):
        if self.original_df is None:
            self.lbl_info.setText("等待加载数据...")
            return
            
        total = len(self.original_df)
        current = len(self.filtered_df)
        filter_cols = ", ".join(self.column_filters.keys()) if self.column_filters else "无"
        
        info = f"<b>数据统计</b><br>"
        info += f"总行数: {total}<br>"
        info += f"当前显示: {current}<br>"
        info += f"已筛选列: {filter_cols}"
        
        self.lbl_info.setText(info)
        self.statusBar().showMessage(f"显示: {current} / {total} | 右键菜单操作 | Ctrl+Z 撤销")

    def save_file(self):
        """保存功能 (Ctrl+S)"""
        if self.original_df is None:
            return
            
        # 强制结束当前的单元格编辑，确保数据同步到 original_df
        self.tableView.setFocus()
        if self.tableView.state() == self.tableView.EditingState:
            self.tableView.setCurrentIndex(self.tableView.currentIndex())
            
        if not self.current_file_path:
            self.save_as_file()
            return
            
        self._do_save(self.current_file_path, self.current_file_type)

    def save_as_file(self):
        """另存为功能"""
        if self.original_df is None:
            return
            
        # 强制结束当前的单元格编辑，确保数据同步到 original_df
        self.tableView.setFocus()
        if self.tableView.state() == self.tableView.EditingState:
            self.tableView.setCurrentIndex(self.tableView.currentIndex())
            
        import time
        start_dialog = time.time()
        save_path = self.file_oper.select_save_path(self.current_file_type)
        dialog_time = (time.time() - start_dialog) * 1000
        
        if not save_path:
            return
            
        # 根据后缀判断类型
        file_type = 'xlsx' if save_path.endswith('.xlsx') else 'csv'
        
        if self._do_save(save_path, file_type):
            self.current_file_path = save_path
            self.current_file_type = file_type
            self.update_window_title() # 更新标题栏和图标
            print(f"DEBUG: SaveAs Dialog Time: {dialog_time:.2f}ms")

    def _do_save(self, path, file_type):
        """执行实际保存逻辑"""
        import time
        start_time = time.time()
        
        try:
            # 保存的是原始数据（包含用户编辑后的内容）
            success, final_path = self.file_oper.write_file(path, self.original_df, file_type)
            
            save_time = (time.time() - start_time) * 1000
            if success:
                self.statusBar().showMessage(f"保存成功：{final_path} (耗时: {save_time:.2f}ms)", 5000)
                # 打印到控制台，方便性能基准测试记录
                print(f"PERF: Save to {final_path} took {save_time:.2f}ms")
                # 保存成功后清理备份（包括中央备份和侧边 .bak 备份）
                self.backup_mgr.clear_all_backups()
                if self.current_file_path:
                    self.backup_mgr.remove_sidecar_backup(self.current_file_path)
                
                # 标记为已保存，重置修改状态
                self.update_history_ui()
                if self.is_modified:
                    self.is_modified = False
                    self.update_window_title()
                
                self._show_message(QMessageBox.Information, "成功", f"文件已成功保存至：\n{final_path}\n\n响应时间: {save_time:.2f}ms")
                return True
        except Exception as e:
            self._show_message(QMessageBox.Critical, "保存失败", str(e))
            return False
        return False

    def show_about_dialog(self):
        """显示关于对话框"""
        dialog = QDialog(self)
        dialog.setWindowTitle("关于软件")
        dialog.setFixedSize(400, 300)
        dialog.setWindowFlags(Qt.FramelessWindowHint | Qt.Dialog)
        dialog.setAttribute(Qt.WA_TranslucentBackground)

        # 设置阴影效果
        shadow = QGraphicsDropShadowEffect()
        shadow.setBlurRadius(20)
        shadow.setXOffset(0)
        shadow.setYOffset(5)
        shadow.setColor(QColor(0, 0, 0, 150))

        # 主容器
        container = QFrame(dialog)
        colors = self.theme_mgr.DARK_COLORS if self.theme_mgr.is_dark else self.theme_mgr.LIGHT_COLORS
        container.setStyleSheet(f"""
            QFrame {{
                background-color: {colors['--bg-widget']};
                border: 1px solid {colors['--border']};
                border-radius: 12px;
            }}
            QLabel {{
                color: {colors['--text-main']};
                background: transparent;
                border: none;
            }}
            QPushButton {{
                background-color: {colors['--accent']};
                color: white;
                border-radius: 6px;
                padding: 8px 20px;
                font-weight: bold;
                border: none;
            }}
            QPushButton:hover {{
                background-color: {colors['--accent-hover']};
            }}
        """)
        container.setGraphicsEffect(shadow)
        
        layout = QVBoxLayout(container)
        layout.setContentsMargins(30, 30, 30, 30)
        layout.setSpacing(15)

        # 标题
        title_label = QLabel("Lightweight Spreadsheet Analysis Software")
        title_label.setStyleSheet("font-size: 16px; font-weight: bold; color: " + colors['--accent'] + ";")
        title_label.setWordWrap(True)
        title_label.setAlignment(Qt.AlignCenter)
        layout.addWidget(title_label)

        # 内容
        info_text = (
            "Version 1.1\n"
            "Developed by JYC\n"
            "Built with Python\n"
            "Release Date: 2026-01-30"
        )
        info_label = QLabel(info_text)
        info_label.setStyleSheet("font-size: 13px; line-height: 1.5;")
        info_label.setAlignment(Qt.AlignCenter)
        layout.addWidget(info_label)

        layout.addStretch()

        # 按钮容器
        btn_layout = QHBoxLayout()
        close_btn = QPushButton("关闭")
        close_btn.setCursor(Qt.PointingHandCursor)
        close_btn.clicked.connect(dialog.accept)
        btn_layout.addStretch()
        btn_layout.addWidget(close_btn)
        btn_layout.addStretch()
        layout.addLayout(btn_layout)

        # 对话框布局
        dialog_layout = QVBoxLayout(dialog)
        dialog_layout.setContentsMargins(10, 10, 10, 10)
        dialog_layout.addWidget(container)

        # 简单的淡入动画
        opacity_anim = QPropertyAnimation(dialog, b"windowOpacity")
        opacity_anim.setDuration(300)
        opacity_anim.setStartValue(0.0)
        opacity_anim.setEndValue(1.0)
        opacity_anim.setEasingCurve(QEasingCurve.OutQuad)
        
        dialog.setWindowOpacity(0.0)
        opacity_anim.start()
        
        dialog.exec_()

    def closeEvent(self, event):
        """窗口关闭事件：处理退出确认、未保存数据提示及清理备份"""
        try:
            # 0. 停止所有后台工作线程
            if hasattr(self, 'loader') and self.loader and self.loader.isRunning():
                self.loader.is_cancelled = True
                self.loader.wait()
            
            if hasattr(self, 'filter_worker') and self.filter_worker and self.filter_worker.isRunning():
                self.filter_worker.is_cancelled = True
                self.filter_worker.wait()
                
            if self.search_dialog:
                self.search_dialog.close()

            # 强制结束当前的单元格编辑，确保最后一次修改被记录
            if self.original_df is not None:
                self.tableView.setFocus()
                if self.tableView.state() == self.tableView.EditingState:
                    self.tableView.setCurrentIndex(self.tableView.currentIndex())

            # 1. 如果有未保存的修改，优先处理保存逻辑
            if self.original_df is not None and self.is_modified:
                file_name = os.path.basename(self.current_file_path) if self.current_file_path else "未命名文件"
                reply = self._show_message(
                    QMessageBox.Question, '保存更改',
                    f"文件 '{file_name}' 有未保存的更改，关闭窗口前是否保存？",
                    QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel,
                    QMessageBox.Save
                )

                if reply == QMessageBox.Save:
                    if self.save_file():
                        # save_file 成功后会清理备份
                        pass
                    else:
                        event.ignore()
                        return
                elif reply == QMessageBox.Discard:
                    # 用户选择不保存
                    pass
                else:
                    # 用户点击取消，直接中止退出
                    event.ignore()
                    return

            # 2. 即使没有未保存的更改，也弹出退出确认对话框（如果是最后一个窗口则提示退出程序，否则提示关闭窗口）
            is_last_window = len(_all_windows) <= 1
            confirm_title = '确认退出' if is_last_window else '确认关闭'
            confirm_msg = "您确定要退出应用程序吗？" if is_last_window else "您确定要关闭当前编辑窗口吗？"
            
            confirm_reply = self._show_message(
                QMessageBox.Question, confirm_title,
                confirm_msg,
                QMessageBox.Ok | QMessageBox.Cancel,
                QMessageBox.Cancel
            )

            if confirm_reply == QMessageBox.Ok:
                # 退出前保存搜索和替换历史
                self.settings.setValue("search_history", self.search_history)
                self.settings.setValue("replace_history", self.replace_history)
                
                # 清理备份
                if self.current_file_path:
                    self.backup_mgr.remove_sidecar_backup(self.current_file_path)
                
                # 清理当前会话的未保存文件备份
                self.backup_mgr.clear_session_backups()
                
                # 从全局列表中移除自己
                if self in _all_windows:
                    _all_windows.remove(self)
                
                # 如果是最后一个窗口，执行全局清理
                if not _all_windows:
                    self.backup_mgr.clear_all_backups()
                
                event.accept()
            else:
                event.ignore()
                
        except Exception as e:
            # 异常处理：确保在发生错误时用户仍能选择是否退出
            print(f"关闭窗口时发生异常: {e}")
            event.accept() # 发生异常时倾向于允许退出，避免程序卡死

if __name__ == "__main__":
    # 设置 Windows 任务栏 AppUserModelID 以确保图标正确显示
    if sys.platform == 'win32':
        import ctypes
        try:
            myappid = u'MyCompany.LightTable.1.0'
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(myappid)
        except:
            pass

    # 启用高 DPI 支持
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps)
    
    app = QApplication(sys.argv)
    
    # 使用创建窗口函数启动第一个窗口
    create_new_window()
    
    sys.exit(app.exec_())
