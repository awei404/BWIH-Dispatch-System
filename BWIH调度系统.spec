# -*- mode: python ; coding: utf-8 -*-
import os


a = Analysis(
    ['desktop_app.py'],
    pathex=[],
    binaries=[],
    datas=[('templates', 'templates'), ('static', 'static'), ('data', 'data')]
          + ([('platform-tools', 'platform-tools')] if os.path.isdir('platform-tools') else []),   # 自带 adb
          + ([('scrcpy', 'scrcpy')] if os.path.isdir('scrcpy') else []),   # 自带 scrcpy（在电脑上操作 PDA）
    hiddenimports=['openpyxl', 'certifi'],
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
    [],
    exclude_binaries=True,
    name='BWIH Dispatch',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['packaging/assets/bwih-dispatch.icns'],
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='BWIH Dispatch',
)
app = BUNDLE(
    coll,
    name='BWIH调度系统.app',
    icon='packaging/assets/bwih-dispatch.icns',
    version='1.9.1',
    bundle_identifier='local.bwih.dispatch',
)
