"""Internal Windows MIDI Services sender kept in a separate process to bound native calls."""
import ctypes
from pathlib import Path
import struct
import sys

import mpk4_layout as L


def _send_update(runtime):
    sys.path.insert(0, str(runtime / 'mpk4_midi2' / 'src'))
    from dynwinrt import RoApartment, projected_lifetime_scope
    from mpk4_midi2.windows.devices.midi2 import (
        MidiApi, MidiClock, MidiEndpointConnection, MidiEndpointConnectionSettings, MidiSession,
    )
    from mpk4_midi2.windows.devices.midi2.enumeration import (
        MidiEndpointDeviceInformation, MidiGroupTerminalBlockDirection as Direction,
    )

    # dynwinrt tries system WinRT activation first, then probes DLL names. Preload the verified
    # app-local DLL by absolute path and exclude the working directory/PATH from those probes.
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    if not kernel32.SetDefaultDllDirectories(0x1000):  # LOAD_LIBRARY_SEARCH_DEFAULT_DIRS
        raise ctypes.WinError(ctypes.get_last_error())
    ctypes.WinDLL(str(runtime / 'native' / 'Windows.Devices.Midi2.dll'))

    with RoApartment(), projected_lifetime_scope():
        if not MidiApi.ensure_service_available():
            raise RuntimeError('MIDI service unavailable; check that Windows is not in Legacy MIDI mode.')

        target = None
        for endpoint in MidiEndpointDeviceInformation.find_all():
            if endpoint is None:
                continue
            parent = endpoint.get_parent_device_information()
            if parent is None or (parent.usb_vendor_id, parent.usb_product_id) != (L.VID, L.PID):
                continue
            if target is not None:
                raise RuntimeError('Multiple MPK mini IV MIDI endpoints found; connect only one device.')
            target = endpoint
        if target is None:
            raise RuntimeError(f'No MPK mini IV MIDI endpoint (USB {L.VID:04X}:{L.PID:04X}) found.')
        if not any(block is not None and block.first_group.index == 0 and block.group_count == 1
                   and block.direction in (Direction.BlockInput, Direction.Bidirectional)
                   for block in target.get_group_terminal_blocks()):
            raise RuntimeError('MPK mini IV group index 0 is not available for sending to the device.')

        # Cable 0, one complete SysEx7 UMP (type 3, group 0, status 0, six data bytes).
        words = struct.unpack('>II', b'\x30\x06' + L.SYSEX_ENTER_UPDATE[1:-1])
        name = target.name
        with MidiSession.create('MPK mini IV Flasher') as session:
            settings = MidiEndpointConnectionSettings(True)  # Wait for send completion, not a device acknowledgement.
            conn = session.create_endpoint_connection(target.endpoint_device_id, settings)
            if conn is None or not conn.open():
                raise RuntimeError('Could not open the MPK mini IV MIDI endpoint.')
            result = conn.send_single_message_words(MidiClock.get_timestamp_constant_send_immediately(), *words)
            if not MidiEndpointConnection.send_message_succeeded(result):
                raise RuntimeError(f'Update SysEx rejected: {result.name} (0x{int(result):08X}).')
        return f'{name} (group index 0)'


if __name__ == '__main__':
    if len(sys.argv) != 3 or sys.argv[1] != '--send-update':
        sys.exit('Use mpk4_flash.py enter-update --send.')
    if sys.platform != 'win32' or sys.getwindowsversion().build < 26200:
        sys.exit('Windows MIDI Services automatic entry requires Windows 11 25H2 or later.')
    try:
        print(_send_update(Path(sys.argv[2])))
    except (ImportError, OSError, RuntimeError) as e:
        sys.exit(str(e))
