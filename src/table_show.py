import pandas as pd
from PyQt5.QtWidgets import QStyledItemDelegate, QStyle
from PyQt5.QtCore import QAbstractTableModel, Qt, QModelIndex, QVariant, pyqtSignal
from PyQt5.QtGui import QColor, QBrush, QPen

class PandasModel(QAbstractTableModel):
    """
    一个增强的将 Pandas DataFrame 适配到 QTableView 的 Model
    """
    dataAboutToBeChanged = pyqtSignal(str) # 在数据改变前发射信号

    def __init__(self, data, theme_mgr=None):
        super().__init__()
        self._data = data
        self._highlighted_cells = set() # 存储需要高亮的单元格 (row, col)
        self._active_cell = None # 当前激活的搜索单元格 (row, col)
        self.theme_mgr = theme_mgr
        self.update_colors()
        
    def update_colors(self):
        """根据当前主题更新颜色"""
        if self.theme_mgr:
            colors = self.theme_mgr.get_table_colors()
            self.highlight_color = colors['highlight']
            self.active_color = colors['active']
            self.highlight_text_color = colors['text']
        else:
            self.highlight_color = QColor("#ffeb3b") # 默认黄色
            self.active_color = QColor("#ff9800")    # 默认橙色
            self.highlight_text_color = QColor("#000000") # 默认黑色

    def rowCount(self, parent=QModelIndex()):
        return self._data.shape[0]

    def columnCount(self, parent=QModelIndex()):
        return self._data.shape[1]

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return QVariant()
            
        row = index.row()
        col = index.column()
        
        if role == Qt.DisplayRole:
            # 优化：直接访问 underlying numpy array 以提升速度
            val = self._data.iat[row, col]
            if pd.isna(val):
                return ""
            # 对于浮点数，限制显示精度以提升渲染速度
            if isinstance(val, float):
                return f"{val:.4f}".rstrip('0').rstrip('.')
            return str(val)
            
        if role == Qt.EditRole:
            val = self._data.iat[row, col]
            return str(val) if pd.notnull(val) else ""
            
        if role == Qt.BackgroundRole:
            # 优先级：激活项(橙) > 搜索匹配项(黄) > 默认(无)
            if (row, col) == self._active_cell:
                return self.active_color
            if (row, col) in self._highlighted_cells:
                return self.highlight_color
                
        if role == Qt.ForegroundRole:
            # 确保在高亮背景下文字清晰
            if (row, col) == self._active_cell or (row, col) in self._highlighted_cells:
                return self.highlight_text_color
                
        # 消除重复高亮异常：当单元格被选中时，如果已有高亮背景，保持高亮背景
        # 这样可以避免 QTableView 默认的蓝色选中背景覆盖掉我们的搜索高亮
                
        return QVariant()

    def flags(self, index):
        if not index.isValid():
            return Qt.ItemIsEnabled
        return Qt.ItemIsSelectable | Qt.ItemIsEnabled | Qt.ItemIsEditable

    def setData(self, index, value, role=Qt.EditRole):
        if index.isValid() and role == Qt.EditRole:
            try:
                col = index.column()
                row = index.row()
                original_value = self._data.iloc[row, col]
                
                # 检查值是否真的改变了
                if str(original_value) == str(value):
                    return True

                # 在实际修改数据前发射信号
                self.dataAboutToBeChanged.emit("单元格编辑")
                
                # 智能类型检测与转换
                new_val = self._smart_convert(value)
                
                # 检查是否需要转换列类型以避免 pandas 警告
                col_name = self._data.columns[col]
                if not pd.api.types.is_object_dtype(self._data[col_name]):
                    # 如果新值类型与列不匹配，转换为 object 类型以支持混合存储
                    if new_val is not None and not isinstance(new_val, type(original_value)):
                        self._data[col_name] = self._data[col_name].astype(object)
                
                # 使用 at 进行赋值，对于混合类型更安全
                self._data.at[self._data.index[row], self._data.columns[col]] = new_val
                
                # 实时同步高亮状态：如果数据改变，清除该单元格的高亮和激活状态
                # 因为原始搜索结果是基于旧数据的，数据改变后高亮不再准确
                modified = False
                if (row, col) in self._highlighted_cells:
                    self._highlighted_cells.discard((row, col))
                    modified = True
                if (row, col) == self._active_cell:
                    self._active_cell = None
                    modified = True
                
                roles = [role, Qt.DisplayRole]
                if modified:
                    roles.append(Qt.BackgroundRole)
                    roles.append(Qt.ForegroundRole)
                
                self.dataChanged.emit(index, index, roles)
                return True
            except Exception:
                return False
        return False

    def headerData(self, section, orientation, role):
        if role == Qt.DisplayRole:
            if orientation == Qt.Horizontal:
                return str(self._data.columns[section])
            if orientation == Qt.Vertical:
                return str(self._data.index[section])
        return QVariant()

    def setHighlights(self, cell_indices):
        """批量设置高亮"""
        self._highlighted_cells = set(cell_indices)
        self.layoutChanged.emit()

    def setActiveCell(self, row, col):
        """设置当前激活的单元格"""
        self._active_cell = (row, col)
        self.layoutChanged.emit()

    def clearActiveCell(self):
        """清除激活状态"""
        self._active_cell = None
        self.layoutChanged.emit()

    def setHighlight(self, row, col, active=True):
        """设置或取消单元格高亮"""
        if active:
            self._highlighted_cells.add((row, col))
        else:
            self._highlighted_cells.discard((row, col))
        # 同时更新背景和前景角色
        self.dataChanged.emit(self.index(row, col), self.index(row, col), [Qt.BackgroundRole, Qt.ForegroundRole])

    def clearHighlights(self):
        """清除所有高亮"""
        if not self._highlighted_cells:
            return
        cells = list(self._highlighted_cells)
        self._highlighted_cells.clear()
        for r, c in cells:
            self.dataChanged.emit(self.index(r, c), self.index(r, c), [Qt.BackgroundRole, Qt.ForegroundRole])

    def update_data(self, new_data):
        """更新模型数据而不重新创建模型"""
        self.beginResetModel()
        self._data = new_data
        self._highlighted_cells.clear()
        self._active_cell = None # 修复：更新数据时同时清除激活项
        self.endResetModel()

    def _smart_convert(self, value):
        """
        智能转换输入值的类型：识别整数、浮点数、布尔值和空值
        """
        if value is None or (isinstance(value, str) and value.strip() == ""):
            return None
            
        if not isinstance(value, str):
            return value
            
        val_str = value.strip()
        
        # 1. 尝试布尔值 (不区分大小写)
        val_lower = val_str.lower()
        if val_lower in ('true', 'yes', 'on'):
            return True
        if val_lower in ('false', 'no', 'off'):
            return False
            
        # 2. 尝试整数
        if (val_str.isdigit() or 
            (val_str.startswith('-') and val_str[1:].isdigit())):
            try:
                return int(val_str)
            except ValueError:
                pass
                
        # 3. 尝试浮点数
        try:
            # 如果包含 '.' 或者 'e'/'E' 且能转换成功，则视为浮点数
            if '.' in val_str or 'e' in val_lower:
                return float(val_str)
        except ValueError:
            pass
            
        # 4. 如果以上都不是，返回原字符串
        return value

class HighlightDelegate(QStyledItemDelegate):
    """
    自定义代理：确保搜索高亮的背景色和边框优先级高于系统的选中样式
    同时确保 "<" 和 ">" 等字符被视为纯文本，不被误认为 HTML
    """
    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        # 强制将文本显示为纯文本，防止 Qt 将其误认为 HTML
        # 虽然 QStyleOptionViewItem 没有直接的 textFormat，
        # 但有些版本的 Qt 会检查文本内容。这里我们确保 text 是正确的。
        if isinstance(option.text, str):
            # 确保没有奇怪的格式控制字符
            pass

    def paint(self, painter, option, index):
        # 获取模型中的颜色数据
        bg_color = index.data(Qt.BackgroundRole)
        fg_color = index.data(Qt.ForegroundRole)
        
        # 如果该单元格有特殊背景色（说明是搜索高亮或激活项）
        if isinstance(bg_color, QColor):
            painter.save()
            
            # 1. 绘制高亮背景
            painter.fillRect(option.rect, bg_color)
            
            # 2. 如果是激活项，绘制一个醒目的内边框
            model = index.model()
            if hasattr(model, '_active_cell') and (index.row(), index.column()) == model._active_cell:
                pen = QPen(QColor("#d35400"), 2) # 深橙色边框
                painter.setPen(pen)
                # 稍微缩进一点绘制边框，避免被相邻单元格覆盖
                painter.drawRect(option.rect.adjusted(1, 1, -1, -1))
            
            # 3. 如果单元格被选中，绘制一个半透明的覆盖层或特定的选中标识
            # 这里我们选择保留高亮色，但稍微改变一点边框或添加淡蓝色调，以示选中
            if option.state & QStyle.State_Selected:
                painter.fillRect(option.rect, QColor(255, 255, 255, 40)) # 淡淡的白色半透明层
            
            # 4. 绘制文字 (使用 drawText 确保按纯文本绘制)
            text = str(index.data(Qt.DisplayRole))
            painter.setPen(fg_color if isinstance(fg_color, QColor) else option.palette.text().color())
            painter.drawText(option.rect.adjusted(4, 0, -4, 0), Qt.AlignLeft | Qt.AlignVCenter, text)
            
            painter.restore()
        else:
            # 否则使用默认绘制，但确保它不被当作 HTML
            # 对于 QStyledItemDelegate，最安全的方法是直接调用 drawControl
            # 或者在 super().paint 前微调 option
            super().paint(painter, option, index)

class TableShow:
    def __init__(self, table_view, theme_mgr=None):
        self.table_view = table_view
        self.theme_mgr = theme_mgr
        self._current_model = None

    def load_data(self, df):
        """加载数据到 QTableView"""
        # 始终创建新模型以确保信号绑定和状态清晰
        self._current_model = PandasModel(df, self.theme_mgr)
        self.table_view.setModel(self._current_model)
        
        # 隐藏内部列
        for i, col in enumerate(df.columns):
            if str(col).startswith('_') and str(col).endswith('_'):
                self.table_view.setColumnHidden(i, True)
            else:
                self.table_view.setColumnHidden(i, False)
        
        # 设置自定义代理
        self.delegate = HighlightDelegate(self.table_view)
        self.table_view.setItemDelegate(self.delegate)
        
        return self._current_model
