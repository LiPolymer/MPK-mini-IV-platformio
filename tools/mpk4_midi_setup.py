"""Prepare the Windows MIDI Services dependencies without a separate Python environment."""
import hashlib
from importlib import metadata
import os
from pathlib import Path
import shutil
import subprocess
import sys
import sysconfig
import tempfile
import urllib.request
import zipfile

DYNWINRT = '0.1.0rc24'
SDK_PACKAGE = 'Windows.Devices.Midi2.0.99.92-preview.11.nupkg'
SDK_URL = f'https://github.com/microsoft/MIDI/releases/download/inbox-preview-11/{SDK_PACKAGE}'
SDK_SHA256 = '13afc6e6da2adac309ab8c174352f46f1c0ebe2d79e65475bd6274defb73df74'
CLASSES = ','.join('Windows.Devices.Midi2.' + name for name in (
    'MidiApi', 'MidiClock', 'MidiEndpointConnectionSettings', 'MidiSession',
    'Enumeration.MidiEndpointDeviceInformation',
))
NATIVE_FILES = ('Windows.Devices.Midi2.dll', 'Windows.Devices.Midi2.pri')


def _pip(*args):
    subprocess.run([sys.executable, '-m', 'pip', *args], check=True)


def _ensure_dynwinrt():
    try:
        version = metadata.version('dynwinrt')
    except metadata.PackageNotFoundError:
        print(f'Missing dependency (dynwinrt=={DYNWINRT}), installing...', flush=True)
        _pip('install', '--only-binary=:all:', f'dynwinrt=={DYNWINRT}')
    else:
        if version != DYNWINRT:
            raise RuntimeError(f'dynwinrt {version} is installed; the MIDI bindings require {DYNWINRT}. '
                               'Use a Python environment with the required version.')


def _build_cache(cache, arch):
    refs = sorted((Path(os.environ['SystemRoot']) / 'System32' / 'WinMetadata').glob('*.winmd'))
    if not refs:
        raise RuntimeError('No Windows WinRT reference metadata found in System32/WinMetadata.')
    native = cache / 'native'
    native.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='mpk4-midi-', dir=cache) as tmp:
        scratch = Path(tmp)
        # Codegen is only needed to populate the cache; do not install it into the flasher environment.
        _pip('download', '--no-deps', '--only-binary=:all:', '--dest', str(scratch),
             f'dynwinrt-codegen=={DYNWINRT}')
        wheel, = scratch.glob('dynwinrt_codegen-*.whl')
        codegen = scratch / 'dynwinrt-codegen.exe'
        with zipfile.ZipFile(wheel) as archive:
            executable, = (name for name in archive.namelist() if name.endswith('.data/scripts/dynwinrt-codegen.exe'))
            with archive.open(executable) as source, codegen.open('wb') as out:
                shutil.copyfileobj(source, out)

        archive = scratch / SDK_PACKAGE
        print(f'Downloading {SDK_PACKAGE}...', flush=True)
        with urllib.request.urlopen(SDK_URL, timeout=60) as source, archive.open('wb') as out:
            shutil.copyfileobj(source, out)
        with archive.open('rb') as source:
            if hashlib.file_digest(source, 'sha256').hexdigest() != SDK_SHA256:
                raise RuntimeError('Windows MIDI Services preview SDK SHA-256 mismatch.')

        refs_file = scratch / 'refs.txt'
        refs_file.write_text('\n'.join(map(str, refs)), encoding='utf-8')
        with zipfile.ZipFile(archive) as sdk:
            winmd = sdk.extract('ref/native/Windows.Devices.Midi2.winmd', scratch)
            subprocess.run([codegen, 'generate', '--winmd', winmd, '--ref-list', refs_file,
                            '--class-name', CLASSES, '--lang', 'py', '--no-pyi',
                            '--output', cache / 'mpk4_midi2'], check=True, stdout=subprocess.DEVNULL)
            for name in NATIVE_FILES:
                staged = scratch / name
                with sdk.open(f'runtimes/{arch}/native/{name}') as source, staged.open('wb') as out:
                    shutil.copyfileobj(source, out)
                staged.replace(native / name)


def prepare():
    """Install missing Python dependencies in this interpreter and return the app-local cache directory."""
    if sys.platform != 'win32' or sys.getwindowsversion().build < 26200:
        raise RuntimeError('Automatic MIDI entry requires Windows 11 25H2 or later.')
    arch = {'win-amd64': 'win-x64', 'win-arm64': 'win-arm64'}.get(sysconfig.get_platform())
    if arch is None or sys.implementation.name != 'cpython' or not (3, 11) <= sys.version_info[:2] <= (3, 14):
        raise RuntimeError('Windows MIDI setup requires x64 or ARM64 CPython 3.11–3.14.')

    key = hashlib.sha256(f'{SDK_SHA256}:{DYNWINRT}:{CLASSES}'.encode()).hexdigest()[:16]
    cache = Path(__file__).resolve().parent / 'win-midi' / 'runtime' / f'{arch}-{key}'
    projection = cache / 'mpk4_midi2' / 'src' / 'mpk4_midi2' / '__init__.py'
    try:
        _ensure_dynwinrt()
        if not projection.is_file() or not all((cache / 'native' / name).is_file() for name in NATIVE_FILES):
            _build_cache(cache, arch)
    except (OSError, ValueError, subprocess.CalledProcessError, zipfile.BadZipFile) as e:
        raise RuntimeError(f'Setup failed: {e}') from e
    return cache
