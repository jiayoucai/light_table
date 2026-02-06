from PyQt5.QtCore import QObject, pyqtSignal, QSettings, Qt
from PyQt5.QtGui import QColor
import sys

class ThemeManager(QObject):
    """主题管理器：管理全局颜色方案、QSS 加载及持久化"""
    theme_changed = pyqtSignal(str) # 主题切换信号: 'light' 或 'dark'

    # 浅色模式调色板
    LIGHT_COLORS = {
        '--bg-main': '#f8f9fa',
        '--bg-widget': '#ffffff',
        '--bg-sidebar': '#ffffff',
        '--text-main': '#212529',
        '--text-muted': '#6c757d',
        '--border': '#bdc3c7',       # 稍微加深边框颜色（原为 #dee2e6）
        '--accent': '#3498db',
        '--accent-hover': '#2980b9',
        '--table-header': '#ebedef', # 稍微加深表头
        '--table-grid': '#dcdde1',   # 加深网格线（原为 #e9ecef）
        '--highlight-bg': '#ffeb3b',
        '--active-bg': '#ff9800',
        '--selection-bg': '#3498db',
        '--selection-text': '#ffffff'
    }

    # 深色模式调色板 (符合 WCAG 对比度标准)
    DARK_COLORS = {
        '--bg-main': '#1a1a1a',      
        '--bg-widget': '#2d2d2d',    
        '--bg-sidebar': '#252525',   
        '--text-main': '#f0f0f0',    
        '--text-muted': '#b0b0b0',   
        '--border': '#454545',       # 稍微加深边框（原为 #404040）
        '--accent': '#3498db',       
        '--accent-hover': '#5dade2', 
        '--table-header': '#383838', # 稍微加深表头（原为 #333333）
        '--table-grid': '#4a4a4a',   # 显著加深网格线（原为 #3d3d3d）
        '--highlight-bg': '#7d5d00', 
        '--active-bg': '#a35200',    
        '--selection-bg': '#3498db',
        '--selection-text': '#ffffff'
    }

    def __init__(self):
        super().__init__()
        self.settings = QSettings("ExcelSoftware", "ThemeSettings")
        self._current_theme = self.settings.value("theme", "auto")
        self._is_dark = self.is_system_dark() if self._current_theme == "auto" else (self._current_theme == "dark")

    @property
    def current_theme(self):
        return self._current_theme

    @property
    def is_dark(self):
        return self._is_dark

    def is_system_dark(self):
        """检测系统是否为深色模式 (Windows 实现)"""
        if sys.platform == 'win32':
            try:
                import winreg
                registry = winreg.ConnectRegistry(None, winreg.HKEY_CURRENT_USER)
                key = winreg.OpenKey(registry, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize")
                value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
                return value == 0
            except Exception:
                return False
        return False

    def toggle_theme(self):
        new_theme = "light" if self._is_dark else "dark"
        self.apply_theme(new_theme)

    def apply_theme(self, theme_name):
        """应用指定主题"""
        if theme_name == "auto":
            self._is_dark = self.is_system_dark()
        else:
            self._is_dark = (theme_name == "dark")
        
        self._current_theme = theme_name
        self.settings.setValue("theme", theme_name)
        
        # 发射信号
        self.theme_changed.emit("dark" if self._is_dark else "light")

    def set_window_dark_mode(self, window, is_dark):
        """设置 Windows 窗口标题栏为深色模式"""
        if sys.platform != 'win32':
            return
            
        try:
            import ctypes
            from ctypes import wintypes
            
            # DWMWA_USE_IMMERSIVE_DARK_MODE = 20
            # 在某些版本的 Windows 10 上可能是 19
            # 我们两个都尝试设置
            hwnd = int(window.winId())
            rendering_policy = 20
            value = ctypes.c_int(1 if is_dark else 0)
            
            # 调用 DwmSetWindowAttribute
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd, 
                rendering_policy, 
                ctypes.byref(value), 
                ctypes.sizeof(value)
            )
            
            # 兼容旧版 Windows 10
            rendering_policy_old = 19
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd, 
                rendering_policy_old, 
                ctypes.byref(value), 
                ctypes.sizeof(value)
            )
            
            # 强制刷新窗口非客户区以应用标题栏颜色变化
            # 不再检查 isVisible()，因为在 showEvent 中可能处于刚要显示的状态
            user32 = ctypes.windll.user32
            SWP_NOMOVE = 0x0002
            SWP_NOSIZE = 0x0001
            SWP_NOZORDER = 0x0004
            SWP_FRAMECHANGED = 0x0020
            user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, 
                               SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_FRAMECHANGED)
            
            # 对于某些极端情况，发送一个重绘消息
            WM_NCPAINT = 0x0085
            user32.SendMessageW(hwnd, WM_NCPAINT, 1, 0)
        except Exception as e:
            print(f"Failed to set title bar dark mode: {e}")

    def get_qss(self):
        """生成基于当前主题的 QSS"""
        colors = self.DARK_COLORS if self._is_dark else self.LIGHT_COLORS
        
        qss = f"""
        QMainWindow {{
            background-color: {colors['--bg-main']};
            color: {colors['--text-main']};
        }}
        
        QWidget {{
            background-color: {colors['--bg-widget']};
            color: {colors['--text-main']};
            font-family: 'Segoe UI', 'Microsoft YaHei', sans-serif;
            font-size: 10pt;
        }}
        
        QTableView {{
            background-color: {colors['--bg-widget']};
            gridline-color: {colors['--table-grid']};
            border: 1px solid {colors['--border']};
            selection-background-color: {colors['--selection-bg']};
            selection-color: {colors['--selection-text']};
        }}
        
        QHeaderView::section {{
            background-color: {colors['--table-header']};
            color: {colors['--text-muted']};
            padding: 4px;
            border: 1px solid {colors['--border']};
        }}
        
        QTableCornerButton::section {{
            background-color: {colors['--table-header']};
            border: 1px solid {colors['--border']};
        }}
        
        QAbstractScrollArea::corner {{
            background: {colors['--bg-main']};
            border: 1px solid {colors['--border']};
        }}
        
        QScrollBar:vertical {{
            background: transparent;
            width: 10px;
            margin: 0px;
        }}
        
        QScrollBar::handle:vertical {{
            background: {colors['--border']};
            min-height: 30px;
            border-radius: 5px;
            margin: 2px;
        }}
        
        QScrollBar::handle:vertical:hover {{
            background: {colors['--text-muted']};
        }}
        
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
            height: 0px;
            background: none;
        }}
        
        QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
            background: transparent;
        }}
        
        QScrollBar:horizontal {{
            background: transparent;
            height: 10px;
            margin: 0px;
        }}
        
        QScrollBar::handle:horizontal {{
            background: {colors['--border']};
            min-width: 30px;
            border-radius: 5px;
            margin: 2px;
        }}
        
        QScrollBar::handle:horizontal:hover {{
            background: {colors['--text-muted']};
        }}
        
        QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
            width: 0px;
            background: none;
        }}
        
        QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
            background: transparent;
        }}
        
        QPushButton {{
            background-color: {colors['--accent']};
            color: white;
            border: none;
            padding: 6px 12px;
            border-radius: 4px;
            font-weight: 500;
        }}

        QPushButton:hover {{
            background-color: {colors['--accent-hover']};
        }}

        QPushButton:pressed {{
            background-color: {colors['--accent']};
            padding-top: 7px;
            padding-bottom: 5px;
        }}

        QPushButton#secondary {{
            background-color: transparent;
            color: {colors['--text-main']};
            border: 1px solid {colors['--border']};
            padding: 8px 16px;
            min-width: 100px;
            min-height: 32px;
        }}

        QPushButton#secondary:hover {{
            background-color: {colors['--table-header']};
            border: 1px solid {colors['--accent']};
        }}

        QPushButton:disabled {{
            background-color: {colors['--border']};
            color: {colors['--text-muted']};
        }}
        
        QLineEdit {{
            background-color: {colors['--bg-main']};
            border: 1px solid {colors['--border']};
            border-radius: 4px;
            padding: 4px;
            color: {colors['--text-main']};
        }}
        
        QLineEdit:focus {{
            border: 1px solid {colors['--accent']};
        }}
        
        QListWidget {{
            background-color: {colors['--bg-widget']};
            border: 1px solid {colors['--border']};
            selection-background-color: {colors['--selection-bg']};
            selection-color: {colors['--selection-text']};
        }}
        
        QStatusBar {{
            background-color: {colors['--bg-main']};
            color: {colors['--text-muted']};
            border-top: 1px solid {colors['--border']};
        }}
        
        QMenuBar {{
            background-color: {colors['--bg-main']};
            color: {colors['--text-main']};
            border-bottom: 1px solid {colors['--border']};
        }}
        
        QMenu {{
            background-color: {colors['--bg-widget']};
            border: 1px solid {colors['--border']};
        }}
        
        QMenu::item:selected {{
            background-color: {colors['--accent']};
            color: white;
        }}
        
        QDialog, QMessageBox, QProgressDialog {{
            background-color: {colors['--bg-widget']};
            color: {colors['--text-main']};
        }}
        
        QLabel {{
            background-color: transparent;
            color: {colors['--text-main']};
        }}
        
        QCheckBox {{
            spacing: 8px;
            color: {colors['--text-main']};
            background-color: transparent;
        }}
        
        QCheckBox::indicator {{
            width: 18px;
            height: 18px;
            border: 1px solid {colors['--border']};
            border-radius: 3px;
            background-color: {colors['--bg-main']};
        }}
        
        QCheckBox::indicator:unchecked:hover {{
            border: 1px solid {colors['--accent']};
        }}
        
        QCheckBox::indicator:checked {{
            background-color: {colors['--accent']};
            border: 1px solid {colors['--accent']};
        }}
        
        QComboBox {{
            background-color: {colors['--bg-main']};
            border: 1px solid {colors['--border']};
            border-radius: 4px;
            padding: 4px;
            color: {colors['--text-main']};
        }}
        
        QComboBox::drop-down {{
            border: none;
        }}
        
        QComboBox QAbstractItemView {{
            background-color: {colors['--bg-widget']};
            border: 1px solid {colors['--border']};
            selection-background-color: {colors['--accent']};
            selection-color: white;
        }}

        QTabWidget {{
            background-color: transparent;
        }}

        QTabWidget::pane {{
            border: 1px solid {colors['--border']};
            background-color: {colors['--bg-widget']};
            top: -1px;
            border-radius: 4px;
        }}

        QTabWidget::tab-bar {{
            left: 5px;
        }}

        QTabBar::tab {{
            background-color: {colors['--bg-main']};
            color: {colors['--text-muted']};
            border: 1px solid {colors['--border']};
            border-bottom: none;
            padding: 8px 20px;
            min-width: 80px;
            border-top-left-radius: 4px;
            border-top-right-radius: 4px;
            margin-right: 2px;
        }}

        QTabBar::tab:selected {{
            background-color: {colors['--bg-widget']};
            color: {colors['--text-main']};
            border-bottom: 2px solid {colors['--accent']};
            font-weight: bold;
        }}

        QTabBar::tab:!selected:hover {{
            background-color: {colors['--table-header']};
            color: {colors['--text-main']};
        }}

        QToolBar {{
            background-color: {colors['--bg-main']};
            border-bottom: 1px solid {colors['--border']};
            spacing: 8px;
            padding: 6px;
        }}

        QToolButton {{
            background-color: transparent;
            border: 1px solid transparent;
            border-radius: 4px;
            padding: 4px;
            color: {colors['--text-main']};
        }}

        QToolButton:hover {{
            background-color: {colors['--table-header']};
            border: 1px solid {colors['--border']};
        }}

        QToolButton:pressed {{
            background-color: {colors['--border']};
        }}

        QToolButton::menu-indicator {{
            image: none;
        }}

        QSplitter::handle {{
            background-color: {colors['--border']};
        }}

        QSplitter::handle:horizontal {{
            width: 2px;
        }}

        QSplitter::handle:vertical {{
            height: 2px;
        }}

        QSplitter::handle:hover {{
            background-color: {colors['--accent']};
        }}
        """
        return qss

    def get_table_colors(self):
        """获取表格渲染所需的颜色对象"""
        colors = self.DARK_COLORS if self._is_dark else self.LIGHT_COLORS
        return {
            'highlight': QColor(colors['--highlight-bg']),
            'active': QColor(colors['--active-bg']),
            'text': QColor(colors['--text-main'])
        }
