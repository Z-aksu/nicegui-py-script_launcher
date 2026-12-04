import sys

from PyInstaller.utils.hooks import collect_data_files, copy_metadata

from launcher import TITLE

icon = 'launcher/assets/launcher.ico'
datas = [
    (icon, 'launcher/assets'),
    ('launcher/ui/*.css', 'launcher/ui'),
    ('launcher/ui/*.js', 'launcher/ui'),
    *collect_data_files('nicegui'),
    *collect_data_files('webview'),
    *copy_metadata('nicegui'),
    *copy_metadata('pywebview'),
]
hiddenimports = [
    'uvicorn.logging', 'uvicorn.loops.auto', 'uvicorn.protocols.http.auto',
    'uvicorn.protocols.websockets.auto', 'uvicorn.lifespan.on',
]
binaries = []
if sys.platform == 'win32':
    datas += [*collect_data_files('pythonnet'), *copy_metadata('pythonnet')]
    hiddenimports += ['pystray._win32', 'webview.platforms.winforms', 'webview.platforms.edgechromium']
elif sys.platform == 'darwin':
    from launcher.build_macos_helpers import build_helpers

    hiddenimports += ['webview.platforms.cocoa']
    binaries = [(str(path), 'launcher/macos_helpers') for path in build_helpers()]

analysis = Analysis(['script_launcher.py'], binaries=binaries, datas=datas, hiddenimports=hiddenimports)
archive = PYZ(analysis.pure)

if sys.platform == 'darwin':
    exe = EXE(archive, analysis.scripts, exclude_binaries=True, name=TITLE, console=False, upx=False)
    collected = COLLECT(exe, analysis.binaries, analysis.datas, name=TITLE, upx=False)
    # PyInstaller converts the shared icon to ICNS and registers it in the app bundle.
    app = BUNDLE(collected, name=f'{TITLE}.app', icon=icon, bundle_identifier='local.nicegui.scriptworkbench')
else:
    exe = EXE(
        archive, analysis.scripts, analysis.binaries, analysis.datas,
        name=TITLE, console=False, icon=icon, upx=False,
    )
