# -*- mode: python ; coding: utf-8 -*-

from PyInstaller.utils.hooks import collect_submodules

# Pygments 的 lexer/style 由运行时 importlib 动态加载，静态分析收不全
hiddenimports = (collect_submodules('pygments.lexers')
                 + collect_submodules('pygments.styles')
                 + ['PIL.WebPImagePlugin'])

a = Analysis(
    ['work_timer.py'],
    pathex=[],
    binaries=[],
    datas=[('assets/girl', 'assets/girl'), ('assets/icon.ico', 'assets/icon.ico')],
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='WorkTimer',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=['PIL/*'],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['assets/icon.ico'],
)
