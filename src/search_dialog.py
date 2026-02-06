import re
import pandas as pd
from PyQt5.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLineEdit, 
                             QPushButton, QCheckBox, QListWidget, QListWidgetItem, 
                             QLabel, QComboBox, QCompleter, QTabWidget, QWidget,
                             QMessageBox, QFormLayout, QAbstractItemView, QStyle)
from PyQt5.QtCore import Qt, pyqtSignal, QThread, QObject, QSettings, QPoint, QSize

def compile_regex(pattern, options):
    """统一的正则表达式编译逻辑"""
    case_sensitive = options.get('case_sensitive', False)
    whole_word = options.get('whole_word', False)
    use_regex = options.get('use_regex', False)
    
    flags = 0 if case_sensitive else re.IGNORECASE
    
    if not use_regex:
        search_term = re.escape(pattern)
    else:
        search_term = pattern

    if whole_word:
        # 如果是正则表达式，使用前后锚点；否则使用单词边界
        search_term = f"^{search_term}$" if use_regex else f"\\b{search_term}\\b"
        
    return re.compile(search_term, flags)

class SearchWorker(QThread):
    """异步搜索工作线程"""
    finished = pyqtSignal(list) # 返回 [(row, col, value, col_name)]
    progress = pyqtSignal(int)

    def __init__(self, df, pattern, options):
        super().__init__()
        self.df = df
        self.pattern = pattern
        self.options = options
        self._is_cancelled = False

    def cancel(self):
        self._is_cancelled = True

    def run(self):
        results = []
        if self.df is None or not self.pattern:
            self.finished.emit([])
            return

        try:
            regex = compile_regex(self.pattern, self.options)
            search_term = regex.pattern
            flags = regex.flags
            column_name = self.options.get('column_name')

            # 优化：使用 Pandas 的向量化操作进行初步筛选
            mask = pd.Series(False, index=self.df.index)
            search_cols = [column_name] if column_name else self.df.columns
            for col in search_cols:
                if self._is_cancelled: break
                # 排除辅助列
                if col == "_raw_index_": continue
                mask |= self.df[col].astype(str).str.contains(search_term, regex=True, flags=flags)
            
            # 获取匹配的行
            matched_rows = self.df[mask]
            
            # 提取具体单元格位置
            total_matches = 0
            for idx, row in matched_rows.iterrows():
                if self._is_cancelled: break
                row_idx = self.df.index.get_loc(idx)
                
                if column_name:
                    # 仅检查指定列
                    col_idx = self.df.columns.get_loc(column_name)
                    value = row[column_name]
                    val_str = str(value)
                    if regex.search(val_str):
                        results.append((row_idx, col_idx, val_str, column_name))
                        total_matches += 1
                else:
                    # 检查所有列
                    for col_idx, value in enumerate(row):
                        # 排除辅助列
                        if self.df.columns[col_idx] == "_raw_index_": continue
                        val_str = str(value)
                        if regex.search(val_str):
                            results.append((row_idx, col_idx, val_str, self.df.columns[col_idx]))
                            total_matches += 1
                
                if total_matches > 5000: # 限制总结果数以防内存溢出
                    break

            self.finished.emit(results)
        except Exception as e:
            print(f"搜索出错: {e}")
            self.finished.emit([])

class SearchDialog(QDialog):
    """查找和替换对话框"""
    jump_to = pyqtSignal(int, int) # 信号：跳转到指定行列
    highlight_all = pyqtSignal(list) # 信号：高亮所有结果 [(row, col), ...]
    clear_highlight = pyqtSignal() # 信号：清除高亮
    find_next = pyqtSignal() # 信号：查找下一个
    find_prev = pyqtSignal() # 信号：查找上一个
    replace_one = pyqtSignal(int, int, str, str, dict) # row, col, old_val, new_val, options
    replace_all_signal = pyqtSignal(str, str, dict) # search_pattern, replace_str, options

    def __init__(self, parent=None, df=None, history=None, replace_history=None, theme_mgr=None):
        # 传入 parent 但不作为 QDialog 的父组件，而是作为逻辑父组件
        # 这样既能保持信号连接，又能让窗口在任务栏独立显示
        super().__init__(None) 
        self.setWindowFlags(Qt.Window | Qt.WindowMinimizeButtonHint | Qt.WindowMaximizeButtonHint | Qt.WindowCloseButtonHint)
        
        # 保存逻辑引用
        self._logic_parent = parent
        
        # 设置图标（与主程序一致）
        self.setWindowIcon(self.style().standardIcon(QStyle.SP_FileIcon))
        
        # 确保深色模式下背景色能正确应用
        self.setAttribute(Qt.WA_StyledBackground, True)
        
        self.df = df
        self.history = history or []
        self.replace_history = replace_history or []
        self.theme_mgr = theme_mgr
        self.search_worker = None
        self.results = []
        self.current_index = -1
        self._is_internal_selection = False # 内部选择标志，防止循环触发
        
        # 记录上次搜索状态
        self.last_search_pattern = ""
        self.last_search_options = {}
        
        self.init_ui()
        self.load_settings()
        
        # 应用主题
        if self.theme_mgr:
            self.setStyleSheet(self.theme_mgr.get_qss())
            self.theme_mgr.set_window_dark_mode(self, self.theme_mgr.is_dark)
            # 监听主题变化
            self.theme_mgr.theme_changed.connect(self.on_theme_changed)

    def on_theme_changed(self, theme_mode):
        """响应主题切换"""
        if self.theme_mgr:
            self.setStyleSheet(self.theme_mgr.get_qss())
            self.theme_mgr.set_window_dark_mode(self, theme_mode == "dark")

    def load_settings(self):
        """加载窗口位置、大小及搜索偏好"""
        settings = QSettings("MyCompany", "LightTable")
        
        # 恢复窗口几何形状
        pos = settings.value("SearchDialog/pos", QPoint(200, 200))
        size = settings.value("SearchDialog/size", QSize(500, 550))
        self.move(pos)
        self.resize(size)
        
        # 恢复搜索选项
        self.cb_case.setChecked(settings.value("SearchDialog/case_sensitive", False, type=bool))
        self.cb_whole.setChecked(settings.value("SearchDialog/whole_word", False, type=bool))
        self.cb_regex.setChecked(settings.value("SearchDialog/use_regex", False, type=bool))
        self.cb_column_filter.setChecked(settings.value("SearchDialog/column_filter", False, type=bool))
        
        # 恢复最后选择的标签页
        tab_index = settings.value("SearchDialog/current_tab", 0, type=int)
        self.tabs.setCurrentIndex(tab_index)

    def save_settings(self):
        """保存窗口位置、大小及搜索偏好"""
        settings = QSettings("MyCompany", "LightTable")
        
        # 保存窗口几何形状
        settings.setValue("SearchDialog/pos", self.pos())
        settings.setValue("SearchDialog/size", self.size())
        
        # 保存搜索选项
        settings.setValue("SearchDialog/case_sensitive", self.cb_case.isChecked())
        settings.setValue("SearchDialog/whole_word", self.cb_whole.isChecked())
        settings.setValue("SearchDialog/use_regex", self.cb_regex.isChecked())
        settings.setValue("SearchDialog/column_filter", self.cb_column_filter.isChecked())
        
        # 保存当前标签页
        settings.setValue("SearchDialog/current_tab", self.tabs.currentIndex())

    def closeEvent(self, event):
        """窗口关闭时停止工作线程并保存设置"""
        if self.search_worker and self.search_worker.isRunning():
            self.search_worker.cancel()
            self.search_worker.wait()
        self.save_settings()
        super().closeEvent(event)

    def showEvent(self, event):
        """窗口显示时再次确保深色模式应用成功"""
        super().showEvent(event)
        if self.theme_mgr:
            # 1. 立即尝试一次（针对大部分情况）
            self.theme_mgr.set_window_dark_mode(self, self.theme_mgr.is_dark)
            
            # 2. 50ms 后再次尝试（针对句柄刚就绪的情况）
            from PyQt5.QtCore import QTimer
            QTimer.singleShot(50, lambda: self.theme_mgr.set_window_dark_mode(self, self.theme_mgr.is_dark))
            
            # 3. 200ms 后进行最终确认（针对某些 OS 渲染延迟导致顶部失效的情况）
            QTimer.singleShot(200, lambda: self.theme_mgr.set_window_dark_mode(self, self.theme_mgr.is_dark))
            
            # 4. 确保 QSS 也重新应用，防止部分区域渲染不及时
            self.setStyleSheet(self.theme_mgr.get_qss())

    def init_ui(self):
        self.setWindowTitle("查找和替换")
        self.setWindowFlags(self.windowFlags() | Qt.Window) # 确保在任务栏显示独立图标
        self.setMinimumWidth(500)
        self.setMinimumHeight(550)
        
        main_layout = QVBoxLayout(self)
        
        # 创建标签页
        self.tabs = QTabWidget()
        
        # --- 查找标签页 ---
        find_tab = QWidget()
        find_layout = QVBoxLayout(find_tab)
        
        # 查找输入栏 (Find Tab)
        search_form = QFormLayout()
        search_form.setLabelAlignment(Qt.AlignRight)
        search_form.setSpacing(10)
        
        self.search_input = QComboBox()
        self.search_input.setEditable(True)
        self.search_input.addItems(self.history)
        self.search_input.setPlaceholderText("输入搜索内容...")
        self.search_input.setMinimumWidth(300)
        
        completer = QCompleter(self.history)
        completer.setCaseSensitivity(Qt.CaseInsensitive)
        self.search_input.setCompleter(completer)
        
        search_form.addRow("查找内容(N):", self.search_input)
        
        # 选定列名 (Find Tab)
        # 创建一个容器，包含复选框和标签文本，以实现对齐
        col_label_container = QWidget()
        col_label_layout = QHBoxLayout(col_label_container)
        col_label_layout.setContentsMargins(0, 0, 0, 0)
        col_label_layout.setSpacing(4)
        col_label_layout.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        
        self.cb_column_filter = QCheckBox()
        col_label_text = QLabel("选定列名:")
        col_label_layout.addWidget(self.cb_column_filter)
        col_label_layout.addWidget(col_label_text)
        
        self.combo_columns = QComboBox()
        self.combo_columns.setMinimumWidth(300)
        if self.df is not None:
            cols = [c for c in self.df.columns if c != "_raw_index_"]
            self.combo_columns.addItems(cols)
        
        # 初始化状态
        self.combo_columns.setEnabled(False)
        
        # 使用自定义的容器作为 Label
        search_form.addRow(col_label_container, self.combo_columns)
        
        find_layout.addLayout(search_form)
        
        # 查找按钮栏
        find_btn_layout = QHBoxLayout()
        self.btn_search = QPushButton("查找全部")
        self.btn_search.setDefault(True)
        self.btn_search.clicked.connect(self.start_search)
        
        self.btn_next = QPushButton("下一个 (F3)")
        self.btn_next.clicked.connect(self.go_next)
        self.btn_next.setEnabled(False)
        
        self.btn_prev = QPushButton("上一个")
        self.btn_prev.clicked.connect(self.go_prev)
        self.btn_prev.setEnabled(False)
        
        find_btn_layout.addWidget(self.btn_search)
        find_btn_layout.addWidget(self.btn_next)
        find_btn_layout.addWidget(self.btn_prev)
        find_layout.addLayout(find_btn_layout)
        
        self.tabs.addTab(find_tab, "查找(D)")
        
        # --- 替换标签页 ---
        replace_tab = QWidget()
        replace_layout = QVBoxLayout(replace_tab)
        
        # 替换页布局
        replace_form = QFormLayout()
        replace_form.setLabelAlignment(Qt.AlignRight)
        replace_form.setSpacing(10)
        
        # 查找内容 (Replace Tab)
        self.replace_search_input = QComboBox()
        self.replace_search_input.setEditable(True)
        self.replace_search_input.addItems(self.history)
        self.replace_search_input.setPlaceholderText("输入查找内容...")
        
        # 替换为
        self.replace_input = QComboBox()
        self.replace_input.setEditable(True)
        self.replace_input.addItems(self.replace_history)
        self.replace_to_input = self.replace_input
        
        replace_form.addRow("查找内容(N):", self.replace_search_input)
        replace_form.addRow("替换为(E):", self.replace_input)
        
        # 选定列名 (Replace Tab)
        # 创建一个容器，包含复选框和标签文本，以实现对齐
        replace_col_label_container = QWidget()
        replace_col_label_layout = QHBoxLayout(replace_col_label_container)
        replace_col_label_layout.setContentsMargins(0, 0, 0, 0)
        replace_col_label_layout.setSpacing(4)
        replace_col_label_layout.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        
        self.replace_cb_column_filter = QCheckBox()
        replace_col_label_text = QLabel("选定列名:")
        replace_col_label_layout.addWidget(self.replace_cb_column_filter)
        replace_col_label_layout.addWidget(replace_col_label_text)
        
        self.replace_combo_columns = QComboBox()
        self.replace_combo_columns.setMinimumWidth(300)
        if self.df is not None:
            cols = [c for c in self.df.columns if c != "_raw_index_"]
            self.replace_combo_columns.addItems(cols)
            
        # 初始化状态
        self.replace_combo_columns.setEnabled(False)
            
        replace_form.addRow(replace_col_label_container, self.replace_combo_columns)
        
        replace_layout.addLayout(replace_form)
        
        # 替换按钮栏
        replace_btn_layout = QHBoxLayout()
        self.btn_replace_find = QPushButton("查找下一个")
        self.btn_replace_find.clicked.connect(self.start_search_from_replace)
        
        self.btn_replace_one = QPushButton("替换(R)")
        self.btn_replace_one.clicked.connect(self.on_replace_one)
        self.btn_replace_one.setEnabled(False)
        
        self.btn_replace_all = QPushButton("全部替换(A)")
        self.btn_replace_all.clicked.connect(self.on_replace_all)
        
        replace_btn_layout.addWidget(self.btn_replace_find)
        replace_btn_layout.addWidget(self.btn_replace_one)
        replace_btn_layout.addWidget(self.btn_replace_all)
        replace_layout.addLayout(replace_btn_layout)
        
        self.tabs.addTab(replace_tab, "替换(P)")
        
        main_layout.addWidget(self.tabs)
        
        # 选项 (通用)
        options_layout = QHBoxLayout()
        self.cb_case = QCheckBox("区分大小写")
        self.cb_whole = QCheckBox("全词匹配")
        self.cb_regex = QCheckBox("正则表达式")
        
        options_layout.addWidget(self.cb_case)
        options_layout.addWidget(self.cb_whole)
        options_layout.addWidget(self.cb_regex)
        main_layout.addLayout(options_layout)
        
        # 状态栏和结果列表
        status_layout = QHBoxLayout()
        self.lbl_status = QLabel("准备就绪")
        self.btn_clear = QPushButton("清除高亮")
        self.btn_clear.setObjectName("secondary")
        self.btn_clear.clicked.connect(self.on_clear_clicked)
        
        status_layout.addWidget(self.lbl_status)
        status_layout.addStretch()
        status_layout.addWidget(self.btn_clear)
        main_layout.addLayout(status_layout)
        
        self.results_list = QListWidget()
        self.results_list.itemSelectionChanged.connect(self.on_selection_changed)
        self.results_list.setSpacing(2)
        self.results_list.setWordWrap(True)
        self.results_list.setStyleSheet("""
            QListWidget::item {
                border-bottom: 1px solid palette(midlight);
                padding: 8px;
            }
            QListWidget::item:selected {
                background-color: palette(highlight);
                color: palette(highlighted-text);
                border-radius: 4px;
                border-left: 4px solid #d35400;
            }
        """)
        main_layout.addWidget(self.results_list)
        
        # 同步两个查找框的内容
        self.search_input.currentTextChanged.connect(self.on_search_input_changed)
        self.replace_search_input.currentTextChanged.connect(self.on_replace_search_input_changed)
        
        # 快捷键支持
        self.search_input.lineEdit().returnPressed.connect(self.start_search)
        self.replace_search_input.lineEdit().returnPressed.connect(self.start_search_from_replace)
        
        # 连接列筛选逻辑
        self.cb_column_filter.toggled.connect(self.on_column_filter_toggled)
        self.replace_cb_column_filter.toggled.connect(self.on_column_filter_toggled)
        self.combo_columns.currentIndexChanged.connect(self.on_column_index_changed)
        self.replace_combo_columns.currentIndexChanged.connect(self.on_column_index_changed)

    def on_column_filter_toggled(self, checked):
        """处理列筛选复选框切换"""
        # 同步两个标签页的状态
        sender = self.sender()
        if sender == self.cb_column_filter:
            self.replace_cb_column_filter.blockSignals(True)
            self.replace_cb_column_filter.setChecked(checked)
            self.replace_cb_column_filter.blockSignals(False)
        else:
            self.cb_column_filter.blockSignals(True)
            self.cb_column_filter.setChecked(checked)
            self.cb_column_filter.blockSignals(False)
            
        self.combo_columns.setEnabled(checked)
        self.replace_combo_columns.setEnabled(checked)

    def on_column_index_changed(self, index):
        """处理列选择索引切换"""
        # 同步两个标签页的下拉框索引
        sender = self.sender()
        if sender == self.combo_columns:
            self.replace_combo_columns.blockSignals(True)
            self.replace_combo_columns.setCurrentIndex(index)
            self.replace_combo_columns.blockSignals(False)
        else:
            self.combo_columns.blockSignals(True)
            self.combo_columns.setCurrentIndex(index)
            self.combo_columns.blockSignals(False)

    def on_search_input_changed(self, text):
        """同步查找输入框内容"""
        if self.replace_search_input.currentText() != text:
            self.replace_search_input.blockSignals(True)
            self.replace_search_input.setCurrentText(text)
            self.replace_search_input.blockSignals(False)

    def on_replace_search_input_changed(self, text):
        """同步替换页面的查找输入框内容"""
        if self.search_input.currentText() != text:
            self.search_input.blockSignals(True)
            self.search_input.setCurrentText(text)
            self.search_input.blockSignals(False)

    def refresh_columns(self):
        """刷新列名列表"""
        if self.df is not None:
            cols = [c for c in self.df.columns if c != "_raw_index_"]
            # 保存当前选中的列名
            current_col = self.combo_columns.currentText()
            
            self.combo_columns.blockSignals(True)
            self.replace_combo_columns.blockSignals(True)
            
            self.combo_columns.clear()
            self.replace_combo_columns.clear()
            self.combo_columns.addItems(cols)
            self.replace_combo_columns.addItems(cols)
            
            # 尝试恢复之前选中的列
            if current_col in cols:
                idx = cols.index(current_col)
                self.combo_columns.setCurrentIndex(idx)
                self.replace_combo_columns.setCurrentIndex(idx)
            
            self.combo_columns.blockSignals(False)
            self.replace_combo_columns.blockSignals(False)

    def get_search_options(self):
        """获取当前搜索选项"""
        return {
            'case_sensitive': self.cb_case.isChecked(),
            'whole_word': self.cb_whole.isChecked(),
            'use_regex': self.cb_regex.isChecked(),
            'column_name': self.combo_columns.currentText() if self.cb_column_filter.isChecked() else None
        }

    def start_search(self):
        # 根据当前标签页决定搜索词来源
        if self.tabs.currentIndex() == 0: # 查找页
            pattern = self.search_input.currentText().strip()
        else: # 替换页
            pattern = self.replace_search_input.currentText().strip()
            
        if not pattern: return

        # 更新历史记录
        if pattern in self.history:
            self.history.remove(pattern)
        self.history.insert(0, pattern)
        self.history = self.history[:10] # 只保留最近10条
        
        self.btn_search.setEnabled(False)
        self.lbl_status.setText("正在搜索...")
        self.results_list.clear()

        options = self.get_search_options()
        
        # 更新搜索状态
        self.last_search_pattern = pattern
        self.last_search_options = options

        if self.search_worker and self.search_worker.isRunning():
            self.search_worker.cancel()
            self.search_worker.wait()

        self.search_worker = SearchWorker(self.df, pattern, options)
        self.search_worker.finished.connect(self.on_search_finished)
        self.search_worker.start()

    def start_search_from_replace(self):
        """从替换页启动查找"""
        pattern = self.replace_search_input.currentText().strip()
        options = self.get_search_options()
        
        # 如果搜索词和选项都未变，且已有结果，则查找下一个
        if (pattern == self.last_search_pattern and 
            options == self.last_search_options and 
            self.results):
            self.go_next()
        else:
            self.start_search()

    def on_replace_one(self):
        """单个替换"""
        if self.current_index < 0 or self.current_index >= len(self.results):
            # 如果没有选中项，尝试查找第一个
            if self.results:
                self.current_index = 0
                self.jump_to_current()
            else:
                return
            
        replace_text = self.replace_input.currentText()
        
        # 更新替换历史
        if replace_text:
            if replace_text in self.replace_history:
                self.replace_history.remove(replace_text)
            self.replace_history.insert(0, replace_text)
            self.replace_history = self.replace_history[:10]
            
        # 获取当前结果
        idx = self.current_index
        row, col, old_val, col_name = self.results[idx]
        
        # 获取当前搜索选项
        options = self.get_search_options()
        
        # 发射替换信号，包含 options
        self.replace_one.emit(row, col, old_val, replace_text, options)
        
        # 1. 更新本地结果缓存，确保预览区域同步
        # 注意：这里我们无法完全模拟 re.sub 的结果，
        # 但在单步替换中，main.py 会执行替换，
        # 我们这里暂时先同步为 replace_text 的直接结果，
        # 实际更精确的做法是在 main.py 替换后返回新值。
        # 考虑到需求中提到“自动跳转至下一匹配项”，
        # 这里的缓存更新主要是为了让用户看到列表变化。
        new_val_str = str(replace_text)
        self.results[idx] = (row, col, new_val_str, col_name)
        
        # 2. 更新列表项文字
        item = self.results_list.item(idx)
        if item:
            item.setText(f"第 {row+1} 行 | 列: {col_name} \n 内容: {new_val_str}")
            
        # 3. 自动跳转到下一个
        if len(self.results) > 0:
            self.go_next()
        else:
            self.btn_replace_one.setEnabled(False)
            self.lbl_status.setText("替换完成，无更多结果")
        
    def on_replace_all(self):
        """全部替换"""
        search_pattern = self.replace_search_input.currentText().strip()
        if not search_pattern:
            return
            
        replace_text = self.replace_input.currentText()
        
        # 确认框
        msg_box = QMessageBox(
            QMessageBox.Question, "确认全部替换",
            f"确定要将所有的 \"{search_pattern}\" 替换为 \"{replace_text}\" 吗？\n此操作不可撤销（除非使用主界面的撤销功能）。",
            QMessageBox.Yes | QMessageBox.No, self
        )
        msg_box.setDefaultButton(QMessageBox.No)
        
        # 应用主题和标题栏颜色
        if self.theme_mgr:
            msg_box.setStyleSheet(self.theme_mgr.get_qss())
            self.theme_mgr.set_window_dark_mode(msg_box, self.theme_mgr.is_dark)
            
        reply = msg_box.exec_()
        
        if reply == QMessageBox.Yes:
            # 更新历史记录
            if search_pattern in self.history:
                self.history.remove(search_pattern)
            self.history.insert(0, search_pattern)
            
            if replace_text:
                if replace_text in self.replace_history:
                    self.replace_history.remove(replace_text)
                self.replace_history.insert(0, replace_text)
                self.replace_history = self.replace_history[:10]
                
            options = self.get_search_options()
            self.replace_all_signal.emit(search_pattern, replace_text, options)

    def refresh_results(self):
        """当外部数据变化时刷新当前搜索结果"""
        if not self.isVisible():
            return
            
        if self.last_search_pattern:
            # 记录当前选中项的行列，以便刷新后恢复
            current_pos = None
            if 0 <= self.current_index < len(self.results):
                r, c, v, cn = self.results[self.current_index]
                current_pos = (r, c)
            
            # 重新执行搜索
            self.start_search()
        else:
            # 如果没有搜索内容，清除结果
            self.results_list.clear()
            self.results = []
            self.current_index = -1
            self.update_status()

    def on_search_finished(self, results):
        self.btn_search.setEnabled(True)
        self.results = results
        count = len(results)
        
        # 1. 首先填充结果列表 (必须在 jump_to_current 之前)
        self.results_list.clear()
        for row, col, val, col_name in results[:1000]: # 限制显示前1000条以保证流畅度
            # 格式化显示内容：[行, 列名] 内容
            item_text = f"第 {row+1} 行 | 列: {col_name} \n 内容: {val}"
            item = QListWidgetItem(item_text)
            item.setData(Qt.UserRole, (row, col))
            # 设置一些间距和提示
            item.setToolTip(f"点击跳转到: {col_name} 列, 第 {row+1} 行")
            self.results_list.addItem(item)
        
        if count > 1000:
            self.results_list.addItem(QListWidgetItem("... 结果过多，仅显示前1000条"))
            
        # 2. 更新状态和跳转
        if count > 0:
            self.current_index = 0
            self.btn_next.setEnabled(True)
            self.btn_prev.setEnabled(True)
            self.btn_replace_one.setEnabled(True) # 启用替换按钮
            self.update_status()
            self.jump_to_current()
        else:
            self.current_index = -1
            self.btn_next.setEnabled(False)
            self.btn_prev.setEnabled(False)
            self.btn_replace_one.setEnabled(False) # 禁用替换按钮
            self.lbl_status.setText("未找到匹配结果")

        # 3. 发射高亮信号 (全量高亮)
        if count > 0:
            highlight_indices = [(r, c) for r, c, v, cn in results]
            self.highlight_all.emit(highlight_indices)

    def go_next(self):
        """查找下一个 (循环逻辑)"""
        if not self.results: return
        prev_index = self.current_index
        self.current_index = (self.current_index + 1) % len(self.results)
        
        if self.current_index < prev_index:
            self.lbl_status.setText(f"已回到起始位置: 1 / {len(self.results)}")
        else:
            self.update_status()
            
        self.jump_to_current()

    def go_prev(self):
        """查找上一个 (循环逻辑)"""
        if not self.results: return
        prev_index = self.current_index
        self.current_index = (self.current_index - 1) % len(self.results)
        
        if self.current_index > prev_index:
            self.lbl_status.setText(f"已回到末尾位置: {len(self.results)} / {len(self.results)}")
        else:
            self.update_status()
            
        self.jump_to_current()

    def update_status(self):
        """更新状态栏显示"""
        count = len(self.results)
        self.lbl_status.setText(f"结果: {self.current_index + 1} / {count}")

    def jump_to_current(self):
        """跳转并激活当前结果，同步列表选中状态"""
        if 0 <= self.current_index < len(self.results):
            # 1. 触发主界面跳转高亮
            r, c, v, cn = self.results[self.current_index]
            self.jump_to.emit(r, c)
            
            # 2. 同步列表选中项并滚动
            if self.current_index < self.results_list.count():
                self._is_internal_selection = True
                item = self.results_list.item(self.current_index)
                if item:
                    self.results_list.setCurrentItem(item)
                    # 确保项在视图中心
                    self.results_list.scrollToItem(item, QAbstractItemView.PositionAtCenter)
                self._is_internal_selection = False

    def on_clear_clicked(self):
        self.clear_highlight.emit()
        self.results_list.clear()
        self.results = []
        self.current_index = -1
        self.btn_next.setEnabled(False)
        self.btn_prev.setEnabled(False)
        self.lbl_status.setText("高亮已清除")

    def keyPressEvent(self, event):
        """处理快捷键 F3 / Shift+F3"""
        if event.key() == Qt.Key_F3:
            if event.modifiers() & Qt.ShiftModifier:
                self.go_prev()
            else:
                self.go_next()
        else:
            super().keyPressEvent(event)

    def on_selection_changed(self):
        """处理列表选中项变化，同步到 current_index 并跳转"""
        if self._is_internal_selection: return
        
        current_row = self.results_list.currentRow()
        if 0 <= current_row < len(self.results):
            self.current_index = current_row
            self.update_status()
            
            # 仅执行主界面跳转，不再反向更新列表选中状态
            r, c, v, cn = self.results[self.current_index]
            self.jump_to.emit(r, c)

    def sync_selection(self, row, col):
        """从外部同步选中状态（例如在表格中点击了某个单元格）"""
        if self._is_internal_selection: return
        
        # 查找匹配的搜索结果
        for i, (r, c, v, cn) in enumerate(self.results):
            if r == row and c == col:
                if self.current_index != i:
                    self._is_internal_selection = True
                    self.current_index = i
                    self.results_list.setCurrentRow(i)
                    self.update_status()
                    self._is_internal_selection = False
                break
