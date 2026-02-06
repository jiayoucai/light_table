import pandas as pd
from PyQt5.QtWidgets import QFileDialog

class FileOperate:
    def __init__(self):
        pass

    def select_file(self):
        """弹出文件打开对话框"""
        options = QFileDialog.Options()
        file_path, _ = QFileDialog.getOpenFileName(
            None, "选择文件", "", "All Files (*);;Excel Files (*.xlsx);;CSV Files (*.csv)", options=options
        )
        if file_path:
            file_type = 'xlsx' if file_path.endswith('.xlsx') else 'csv'
            return file_path, file_type
        return None, None

    def read_file(self, file_path, file_type, progress_callback=None):
        """根据文件类型读取数据，支持进度回调"""
        import os
        file_size = os.path.getsize(file_path)
        
        # 对于大文件（>20MB）尝试分块读取以计算进度
        if file_type == 'csv' and file_size > 20 * 1024 * 1024:
            return self._read_csv_with_progress(file_path, file_size, progress_callback)
        
        if file_type == 'xlsx':
            # Excel 读取很难获取中间进度，直接读取
            return pd.read_excel(file_path)
        elif file_type == 'csv':
            for encoding in ['utf-8', 'gbk', 'utf-8-sig']:
                try:
                    return pd.read_csv(file_path, encoding=encoding)
                except UnicodeDecodeError:
                    continue
            raise Exception("无法识别的CSV文件编码")
        else:
            raise Exception("不支持的文件格式")

    def _read_csv_with_progress(self, file_path, total_size, callback):
        """分块读取CSV并汇报进度"""
        chunks = []
        read_size = 0
        encoding = 'utf-8'
        
        # 先探测编码
        for enc in ['utf-8', 'gbk', 'utf-8-sig']:
            try:
                pd.read_csv(file_path, encoding=enc, nrows=5)
                encoding = enc
                break
            except:
                continue

        # 预估每块大小
        chunk_size = 10000 
        reader = pd.read_csv(file_path, encoding=encoding, chunksize=chunk_size)
        
        for i, chunk in enumerate(reader):
            if callback and i % 5 == 0:
                # 粗略估计进度：已读取行数 vs 总大小（不精确但比没有好）
                # 更精确的方法是监听字节流，但 pandas reader 不直接支持
                # 这里我们假设均匀分布，每10000行汇报一次
                # 或者直接用一个模拟进度
                progress = min(95, (i * chunk_size * 100) // (total_size // 100)) # 假设平均每行100字节
                callback(progress)
            chunks.append(chunk)
            
        return pd.concat(chunks, ignore_index=True)

    def select_save_path(self, current_file_type):
        """弹出文件保存对话框"""
        options = QFileDialog.Options()
        filter_str = "Excel Files (*.xlsx)" if current_file_type == 'xlsx' else "CSV Files (*.csv)"
        save_path, _ = QFileDialog.getSaveFileName(
            None, "保存文件", "", f"{filter_str};;All Files (*)", options=options
        )
        return save_path

    def write_file(self, file_path, df, file_type=None):
        """将DataFrame保存到文件，带有错误处理"""
        try:
            if file_path.endswith('.xlsx'):
                df.to_excel(file_path, index=False)
            elif file_path.endswith('.csv'):
                df.to_csv(file_path, index=False, encoding='utf-8-sig')
            else:
                # 如果用户没写后缀，根据传入的原始类型或默认CSV补齐
                if file_type == 'xlsx':
                    file_path += '.xlsx'
                    df.to_excel(file_path, index=False)
                else:
                    file_path += '.csv'
                    df.to_csv(file_path, index=False, encoding='utf-8-sig')
            return True, file_path
        except PermissionError:
            raise Exception(f"权限不足：无法写入文件 '{file_path}'。请检查文件是否被其他程序占用。")
        except OSError as e:
            if "No space left on device" in str(e) or e.errno == 28:
                raise Exception(f"磁盘空间不足：无法保存文件 '{file_path}'。")
            else:
                raise Exception(f"系统错误：{str(e)}")
        except Exception as e:
            raise Exception(f"保存失败：{str(e)}")
