import pandas as pd
import zlib
import pickle
from datetime import datetime
import logging

class HistoryCommand:
    """撤销重做命令基类"""
    def __init__(self, description):
        self.description = description
        self.timestamp = datetime.now()

    def execute(self, df):
        raise NotImplementedError

    def undo(self, df):
        raise NotImplementedError

class DataFrameStateCommand(HistoryCommand):
    """存储完整 DataFrame 状态的命令（使用压缩快照）"""
    def __init__(self, description, old_df, old_visible_indices=None):
        super().__init__(description)
        # 存储压缩后的序列化数据
        self.old_snapshot = self._compress(old_df)
        self.old_visible_indices = old_visible_indices
        self.new_snapshot = None # 待 commit 时保存
        self.new_visible_indices = None

    def commit(self, new_df, new_visible_indices=None):
        """保存操作后的状态"""
        self.new_snapshot = self._compress(new_df)
        self.new_visible_indices = new_visible_indices

    def _compress(self, df):
        """序列化并压缩 DataFrame (使用最快压缩级别)"""
        data = pickle.dumps(df)
        return zlib.compress(data, level=1) # Level 1 is fastest

    def _decompress(self, snapshot):
        """解压并反序列化 DataFrame"""
        if snapshot is None: return None
        data = zlib.decompress(snapshot)
        return pickle.loads(data)

    def get_old_state(self):
        return self._decompress(self.old_snapshot), self.old_visible_indices

    def get_new_state(self):
        return self._decompress(self.new_snapshot), self.new_visible_indices

class AtomicCommand(HistoryCommand):
    """组合多个命令为一个原子操作"""
    def __init__(self, description):
        super().__init__(description)
        self.commands = []

    def add(self, command):
        self.commands.append(command)

    def undo(self, current_df):
        # 注意：AtomicCommand 目前主要用于复合操作，
        # 如果需要支持 visible_indices，可能需要更复杂的返回。
        # 目前系统中主要使用 DataFrameStateCommand。
        result = current_df
        for cmd in reversed(self.commands):
            if hasattr(cmd, 'undo'):
                result = cmd.undo(result)
        return result

    def redo(self, current_df):
        result = current_df
        for cmd in self.commands:
            if hasattr(cmd, 'redo'):
                result = cmd.redo(result)
        return result

class HistoryManager:
    """历史记录管理器：双栈模式，支持内存限制和状态压缩"""
    def __init__(self, max_steps=50, mem_limit_mb=500):
        self.max_steps = max_steps
        self.mem_limit_mb = mem_limit_mb
        self.undo_stack = []
        self.redo_stack = []
        
        # 配置日志
        logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
        self.logger = logging.getLogger("HistoryManager")

    def push(self, command):
        """压入新命令"""
        self.undo_stack.append(command)
        self.redo_stack.clear() # 执行新操作时清空重做栈
        
        # 限制步数
        if len(self.undo_stack) > self.max_steps:
            self.undo_stack.pop(0)
            
        # 检查内存使用并清理（简单估算快照大小）
        self._check_memory_limit()
        # self.logger.info(f"Push: {command.description}. Undo stack size: {len(self.undo_stack)}")

    def commit(self, current_df, current_visible_indices=None):
        """提交当前状态作为最后一个命令的完成状态"""
        if self.undo_stack:
            last_cmd = self.undo_stack[-1]
            if isinstance(last_cmd, DataFrameStateCommand):
                last_cmd.commit(current_df, current_visible_indices)
                self.logger.info(f"Commit: {last_cmd.description}")

    def undo(self, current_df):
        """执行撤销，返回 (旧状态df, 旧可见索引)"""
        if not self.undo_stack:
            return None, None
            
        command = self.undo_stack.pop()
        self.redo_stack.append(command)
        
        self.logger.info(f"Undo: {command.description}")
        if isinstance(command, DataFrameStateCommand):
            return command.get_old_state()
        else:
            # 对于其他类型的命令，可能需要特殊处理
            return command.undo(current_df), None

    def redo(self, current_df):
        """执行重做，返回 (新状态df, 新可见索引)"""
        if not self.redo_stack:
            return None, None
            
        command = self.redo_stack.pop()
        self.undo_stack.append(command)
        
        self.logger.info(f"Redo: {command.description}")
        if isinstance(command, DataFrameStateCommand):
            return command.get_new_state()
        else:
            return command.redo(current_df), None

    def _check_memory_limit(self):
        """检查并清理内存"""
        try:
            # 估算当前所有快照的总大小
            total_size = 0
            for cmd in self.undo_stack:
                if isinstance(cmd, DataFrameStateCommand):
                    total_size += len(cmd.old_snapshot)
                    if cmd.new_snapshot:
                        total_size += len(cmd.new_snapshot)
            
            # 转换为 MB
            total_mb = total_size / (1024 * 1024)
            
            if total_mb > self.mem_limit_mb:
                self.logger.warning(f"Memory limit exceeded: {total_mb:.2f}MB > {self.mem_limit_mb}MB. Cleaning history.")
                # 丢弃最早的 5 步
                for _ in range(min(5, len(self.undo_stack))):
                    self.undo_stack.pop(0)
        except Exception as e:
            self.logger.error(f"Error checking memory limit: {e}")

    def get_stats(self):
        """获取统计信息"""
        return {
            "undo_count": len(self.undo_stack),
            "redo_count": len(self.redo_stack),
            "current_desc": self.undo_stack[-1].description if self.undo_stack else "无操作",
            "undo_list": [cmd.description for cmd in reversed(self.undo_stack)],
            "redo_list": [cmd.description for cmd in reversed(self.redo_stack)]
        }

    def clear(self):
        """清空历史"""
        self.undo_stack.clear()
        self.redo_stack.clear()
