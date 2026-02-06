import os
import json
import time
import pandas as pd
import shutil
from datetime import datetime

class BackupManager:
    """
    文件处理备份系统，负责定期备份、版本管理和崩溃恢复
    """
    def __init__(self, backup_dir="backups", max_backups=5, session_id=None):
        self.backup_dir = backup_dir
        self.max_backups = max_backups
        self.session_id = session_id or "default"
        self.meta_file = os.path.join(self.backup_dir, "backup_meta.json")
        
        if not os.path.exists(self.backup_dir):
            os.makedirs(self.backup_dir)
            
        self._init_meta()

    def _init_meta(self):
        """初始化或读取元数据"""
        if not os.path.exists(self.meta_file):
            self._save_meta({})
        
    def _save_meta(self, data):
        with open(self.meta_file, 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=4, ensure_ascii=False)

    def _get_meta(self):
        try:
            with open(self.meta_file, 'r', encoding='utf-8') as f:
                return json.load(f)
        except:
            return {}

    def create_backup(self, df, original_path, current_step="编辑中"):
        """
        创建数据备份点
        :param df: 当前的 DataFrame 数据
        :param original_path: 原始文件路径
        :param current_step: 当前操作描述
        """
        if df is None: return None
        
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        file_id = os.path.basename(original_path) if original_path else f"unsaved_{self.session_id}"
        backup_filename = f"backup_{file_id}_{timestamp}.pkl"
        backup_path = os.path.join(self.backup_dir, backup_filename)
        
        try:
            # 使用 pickle 格式保存以保留所有 pandas 特性
            df.to_pickle(backup_path)
            
            # 更新元数据
            meta = self._get_meta()
            meta[backup_filename] = {
                "original_path": original_path,
                "session_id": self.session_id,
                "timestamp": timestamp,
                "step": current_step,
                "row_count": len(df)
            }
            self._save_meta(meta)
            
            # 清理旧备份
            self._cleanup_old_backups(original_path)
            
            return backup_path
        except Exception as e:
            print(f"备份失败: {e}")
            return None

    def _cleanup_old_backups(self, original_path):
        """清理超过数量限制的旧备份"""
        meta = self._get_meta()
        # 筛选出属于当前文件且属于当前会话的备份
        file_backups = []
        for k, v in meta.items():
            v_original_path = v.get('original_path')
            v_session_id = v.get('session_id')
            
            # 1. 如果路径相同且不为空
            if original_path and v_original_path == original_path:
                file_backups.append(k)
            # 2. 如果都是未保存文件，且会话 ID 相同
            elif not original_path and not v_original_path and v_session_id == self.session_id:
                file_backups.append(k)
        
        if len(file_backups) > self.max_backups:
            # 按时间排序，删除最早的
            file_backups.sort(key=lambda x: meta[x]['timestamp'])
            to_delete = file_backups[:len(file_backups) - self.max_backups]
            
            for filename in to_delete:
                path = os.path.join(self.backup_dir, filename)
                if os.path.exists(path):
                    os.remove(path)
                del meta[filename]
            
            self._save_meta(meta)

    def update_sidecar_backup(self, df, original_path):
        """
        将当前数据更新到同目录下的 .bak 备份中（使用原格式或 pickle）
        """
        if df is None or not original_path:
            return None
        
        bak_path = original_path + ".bak"
        temp_bak = bak_path + ".tmp"
        
        try:
            # 为了恢复速度和原子性，这里建议使用 pickle
            # 但如果用户明确要求 .bak 可能是为了让其它工具也能读，
            # 不过作为临时保护，pickle 最安全可靠
            df.to_pickle(temp_bak)
            
            # 使用 os.replace 实现原子替换（在 Windows 上也会替换已存在的文件）
            os.replace(temp_bak, bak_path)
            return bak_path
        except Exception as e:
            if os.path.exists(temp_bak):
                os.remove(temp_bak)
            print(f"更新侧边备份失败: {e}")
            return None

    def create_sidecar_backup(self, file_path):
        """
        创建初始侧边备份（物理复制原文件）
        """
        if not file_path or not os.path.exists(file_path):
            return None
        
        bak_path = file_path + ".bak"
        temp_bak = bak_path + ".tmp"
        try:
            # 复制到临时文件再重命名，保证原子性
            shutil.copy2(file_path, temp_bak)
            os.replace(temp_bak, bak_path)
            return bak_path
        except Exception as e:
            if os.path.exists(temp_bak):
                os.remove(temp_bak)
            print(f"创建初始备份失败: {e}")
            return None

    def remove_sidecar_backup(self, file_path):
        """
        删除同目录下的 .bak 临时备份
        """
        if not file_path:
            return
        
        bak_path = file_path + ".bak"
        try:
            if os.path.exists(bak_path):
                os.remove(bak_path)
        except Exception as e:
            print(f"删除侧边备份失败: {e}")

    def check_for_recovery(self):
        """检查是否有可恢复的备份"""
        meta = self._get_meta()
        if not meta: return None
        
        # 返回最近的一个备份
        latest_filename = max(meta.keys(), key=lambda x: meta[x]['timestamp'])
        return {
            "filename": latest_filename,
            "path": os.path.join(self.backup_dir, latest_filename),
            "info": meta[latest_filename]
        }

    def load_backup(self, backup_path):
        """从备份文件恢复数据"""
        try:
            return pd.read_pickle(backup_path)
        except Exception as e:
            print(f"恢复失败: {e}")
            return None

    def clear_session_backups(self):
        """清理当前会话的所有未保存文件备份"""
        meta = self._get_meta()
        to_delete = []
        for k, v in meta.items():
            if not v.get('original_path') and v.get('session_id') == self.session_id:
                to_delete.append(k)
        
        for filename in to_delete:
            path = os.path.join(self.backup_dir, filename)
            if os.path.exists(path):
                try:
                    os.remove(path)
                except:
                    pass
            if filename in meta:
                del meta[filename]
        
        self._save_meta(meta)

    def clear_all_backups(self):
        """成功保存或正常关闭后清理中央备份目录"""
        try:
            if os.path.exists(self.backup_dir):
                # 尝试多次删除，防止文件锁定导致的失败
                for _ in range(3):
                    try:
                        shutil.rmtree(self.backup_dir)
                        break
                    except:
                        time.sleep(0.1)
                
                os.makedirs(self.backup_dir)
                self._init_meta()
        except Exception as e:
            print(f"清理中央备份目录失败: {e}")

    def emergency_cleanup(self, current_file_path=None):
        """
        异常处理中的紧急清理：尝试清理所有可能的临时痕迹
        """
        if current_file_path:
            self.remove_sidecar_backup(current_file_path)
        self.clear_all_backups()
