import pandas as pd

class DataProcess:
    def __init__(self):
        # 定义不同类型对应的操作符
        self.type_operators = {
            'numeric': ['等于', '不等于', '大于', '大于等于', '小于', '小于等于'],
            'text': ['等于', '不等于', '包含', '不包含', '开头是', '结尾是'],
            'datetime': ['等于', '早于', '晚于', '在...之后(含)', '在...之前(含)'],
            'other': ['等于', '不等于']
        }

    def get_column_info(self, df, col_name):
        """
        识别列的数据类型并返回可用操作符
        """
        dtype = df[col_name].dtype
        
        if pd.api.types.is_numeric_dtype(dtype):
            col_type = 'numeric'
        elif pd.api.types.is_datetime64_any_dtype(dtype):
            col_type = 'datetime'
        elif pd.api.types.is_string_dtype(dtype) or pd.api.types.is_object_dtype(dtype):
            # 尝试判断 object 类型是否其实是日期
            try:
                # 取前 100 行非空值尝试转换
                sample = df[col_name].dropna().head(100)
                if not sample.empty and pd.to_datetime(sample, errors='coerce').notnull().all():
                    col_type = 'datetime'
                else:
                    col_type = 'text'
            except:
                col_type = 'text'
        else:
            col_type = 'other'
            
        return col_type, self.type_operators.get(col_type, self.type_operators['other'])

    def filter_data(self, df, col_name, condition, filter_value):
        """
        根据条件动态筛选数据
        """
        if df is None or df.empty:
            return df

        # 获取列类型
        col_type, _ = self.get_column_info(df, col_name)
        
        # 数据转换
        try:
            if col_type == 'numeric':
                filter_value = float(filter_value)
            elif col_type == 'datetime':
                filter_value = pd.to_datetime(filter_value)
                # 确保列也是 datetime 类型以便比较
                if not pd.api.types.is_datetime64_any_dtype(df[col_name]):
                    df[col_name] = pd.to_datetime(df[col_name], errors='coerce')
        except Exception as e:
            raise Exception(f"输入值类型转换失败: {str(e)}")

        # 执行筛选逻辑
        series = df[col_name]
        
        if condition == "等于":
            return df[series == filter_value]
        elif condition == "不等于":
            return df[series != filter_value]
        
        # 数值型/日期型比较
        elif condition in ["大于", "晚于"]:
            return df[series > filter_value]
        elif condition in ["小于", "早于"]:
            return df[series < filter_value]
        elif condition in ["大于等于", "在...之后(含)"]:
            return df[series >= filter_value]
        elif condition in ["小于等于", "在...之前(含)"]:
            return df[series <= filter_value]
        
        # 文本型特有
        elif condition == "包含":
            return df[series.astype(str).str.contains(str(filter_value), na=False)]
        elif condition == "不包含":
            return df[~series.astype(str).str.contains(str(filter_value), na=False)]
        elif condition == "开头是":
            return df[series.astype(str).str.startswith(str(filter_value), na=False)]
        elif condition == "结尾是":
            return df[series.astype(str).str.endswith(str(filter_value), na=False)]
        elif condition == "多选":
            # filter_value 此时应该是一个列表
            if not isinstance(filter_value, list):
                return df
            return df[series.isin(filter_value)]
        
        return df
