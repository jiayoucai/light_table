from PyInstaller.utils.hooks import collect_all

datas = []
binaries = []
hiddenimports = ['pandas._libs.tslibs.base', 'pandas._libs.tslibs.np_datetime', 'pandas._libs.tslibs.nattype', 'pandas._libs.tslibs.timedeltas']

# 仅包含必要的 openpyxl 资源
tmp_ret_oxl = collect_all('openpyxl')
datas += tmp_ret_oxl[0]; binaries += tmp_ret_oxl[1]; hiddenimports += tmp_ret_oxl[2]

# 不再使用 collect_all('matplotlib') 和 collect_all('PIL')，因为它们会包含大量无关资源
# PyInstaller 自带的 hook 通常可以处理这些库，如果报错缺失再针对性添加

a = Analysis(
    ['src\\main.py'],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        'tkinter', 'unittest', 'test', 'pydoc', 'email', 
        'http', 'sqlite3', 'IPython', 'PySide2', 'PySide6',
        'matplotlib.tests', 'matplotlib.sample_data',
        'PIL.ImageShow', 'PIL.ImageQt', 'PIL.ImageGrab',
        'scipy', 'notebook', 'jedi', 'setuptools', 'wheel'
    ],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=None,
    noarchive=False,
)
pyz = PYZ(a.pure, a.zipped_data, cipher=None)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name='LightTable',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
