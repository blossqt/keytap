# PyInstaller spec for Keytap - built by build_app.ps1
import os
from importlib.metadata import distribution

project = os.path.abspath(os.path.join(SPECPATH, '..'))
app_dir = os.path.join(project, 'app')

# comtypes writes its wrappers for UI Automation the first time it is asked
# (build_app.ps1 asks before packaging); a packaged exe cannot write them, so
# they go in ready-made.
hiddenimports = ['keytap', 'keytap.app', 'keytap.focus', 'comtypes', 'comtypes.client',
                 'comtypes.gen', 'comtypes.gen.UIAutomationClient',
                 'comtypes.gen._944DE083_8FB8_45CF_BCB7_C477ACB2F897_0_1_0']
# Windows Hello: imported only when used, so named here.
hiddenimports += ['keytap.hello', 'winrt.runtime', 'winrt.system', 'winrt.windows.foundation',
                  'winrt.windows.security.credentials', 'winrt.windows.security.cryptography',
                  'winrt.windows.storage.streams']
# Passkeys: Windows calls Keytap's COM class (comtypes' local server) in the passkey modules.
hiddenimports += ['keytap.provider', 'keytap.signins', 'keytap.passkeys', 'keytap.cbor', 'keytap.p256',
                  'keytap.package', 'comtypes.server', 'comtypes.server.localserver']

# Qt's plugins, named here rather than left to PyInstaller's Qt hook. The hook
# drops any plugin whose Qt libraries it finds by a second path - and a build
# run from inside a packaged app, such as the Claude desktop app, sees AppData
# by two paths. Grabbit lost every plugin that way once, qwindows.dll included,
# and the exe it made could not open a window.
import PySide6
qt_plugins = os.path.join(os.path.dirname(PySide6.__file__), 'plugins')
qt_plugin_binaries = [
    (os.path.join(qt_plugins, kind, name), os.path.join('PySide6', 'plugins', kind))
    for kind in ('platforms', 'imageformats', 'iconengines', 'styles', 'generic')
    if os.path.isdir(os.path.join(qt_plugins, kind))
    for name in sorted(os.listdir(os.path.join(qt_plugins, kind)))
    # qpdf.dll needs Qt's PDF library, which Keytap has no use for.
    if name.lower().endswith('.dll') and name.lower() != 'qpdf.dll'
]
if not any(dest.endswith('platforms') and src.endswith('qwindows.dll') for src, dest in qt_plugin_binaries):
    raise SystemExit('Qt\'s Windows platform plugin (qwindows.dll) was not found - the exe could not start')

a = Analysis(
    [os.path.join(app_dir, 'main.py')],
    pathex=[app_dir],
    binaries=qt_plugin_binaries,
    datas=[(os.path.join(app_dir, 'keytap', 'ui', 'blossom.bloom'), os.path.join('keytap', 'ui')), (os.path.join(app_dir, 'keytap', 'ui', 'GeistSerif-Regular.ttf'), os.path.join('keytap', 'ui')), (os.path.join(app_dir, 'keytap', 'ui', 'GeistSerif-OFL.txt'), os.path.join('keytap', 'ui')),     # the windows' flower
           (os.path.join(app_dir, 'keytap', 'words.txt'), 'keytap'),           # the generator's passphrase words
           (os.path.join(app_dir, 'keytap', 'public_suffix_list.dat'), 'keytap'),
           (os.path.join(app_dir, 'keytap', 'away_agent.py'), 'keytap'),
           *[(str(dist.locate_file(path)), 'licenses/' + package)
             for package in ('playwright', 'segno')
             for dist in (distribution(package),)
             for path in dist.files if str(path).endswith('.dist-info/licenses/LICENSE')]],
    hiddenimports=hiddenimports,
    hookspath=[],
    excludes=[
        'tkinter', 'unittest', 'pydoc_data', 'lib2to3', 'test',
        'PySide6.QtQml', 'PySide6.QtQuick', 'PySide6.QtQuickWidgets',
        'PySide6.QtDesigner', 'PySide6.QtHelp', 'PySide6.QtTest', 'PySide6.QtSql',
        'PySide6.QtOpenGL', 'PySide6.QtPdf', 'PySide6.QtPdfWidgets', 'PySide6.QtMultimedia',
        'PySide6.QtConcurrent', 'PySide6.QtDBus', 'PySide6.QtXml',
    ],
    noarchive=False,
)

# Left out: parts of Qt nothing here loads, about 13 MB of the download.
#   opengl32sw.dll       a software OpenGL, for windows drawn with OpenGL; these are drawn by the processor
#   qdirect2d.dll        another way of drawing windows, used only when asked for by name
#   Qt's OpenSSL         for HTTPS through Qt (Python, which does the downloading, has its own copy)
#   translations         Qt's own words in other languages, never loaded
def unused(dest):
    dest = dest.replace('\\', '/').lower()
    name = dest.rsplit('/', 1)[-1]
    return (name in ('opengl32sw.dll', 'qdirect2d.dll', 'qopensslbackend.dll',
                     'libcrypto-3-x64.dll', 'libssl-3-x64.dll')
            or dest.startswith('pyside6/translations/'))


a.binaries = [entry for entry in a.binaries if not unused(entry[0])]
a.datas = [entry for entry in a.datas if not unused(entry[0])]

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='Keytap',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    # Windowed by default; set KEYTAP_CONSOLE=1 to build a console variant
    # that prints tracebacks, which is the only way to debug startup failures.
    console=os.environ.get('KEYTAP_CONSOLE') == '1',
    disable_windowed_traceback=False,
    icon=os.path.join(SPECPATH, 'keytap.ico'),
    version=os.path.join(SPECPATH, 'version_info.txt'),
    # PyInstaller's manifest plus Keytap's package identity (see keytap.manifest).
    manifest=os.path.join(SPECPATH, 'keytap.manifest'),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='Keytap',
)
