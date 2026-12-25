"""Optional read-only mixer diagnostics for the builds with ``mixer_types`` in supported_builds."""

import ctypes as C
import json
import struct
from ctypes import wintypes as W
from time import perf_counter

from .errors import describe
from .runtime_memory import _function


POINTER = struct.Struct("<Q")
FLOAT = struct.Struct("<f")


class Region(C.Structure):
    _fields_ = [("base", C.c_void_p), ("allocation_base", C.c_void_p), ("allocation_protect", W.DWORD),
                ("size", C.c_size_t), ("state", W.DWORD), ("protect", W.DWORD), ("kind", W.DWORD)]


def pointer(data, offset=0):
    return POINTER.unpack_from(data, offset)[0]


def normalized(data, offset, maximum):
    value = FLOAT.unpack_from(data, offset)[0]
    return value / maximum if 0 <= value <= maximum else None


def vtable(process, name):
    if process.build.mixer_types is None:
        raise ValueError(f"The mixer diagnosis is not available for Rekordbox {process.build.version}.")
    return process.base + process.build.mixer_types[name]


def typed(process, address, size, expected):
    data = process.read(address, size)
    if pointer(data) != vtable(process, expected):
        raise ValueError("The Rekordbox mixer object does not match the verified type.")
    return data


def mixer_graphs(process, address):
    mixer = typed(process, address, 0x2D0, "mixer")
    start, end = struct.unpack_from("<QQ", mixer, 0x2A0)
    if end - start != 4 * POINTER.size:
        raise ValueError("No uniquely identifiable four-channel mixer.")
    graphs = struct.unpack("<4Q", process.read(start, end - start))
    if len(set(graphs)) != 4:
        raise ValueError("Duplicate channel objects in the Rekordbox mixer.")
    return mixer, graphs


def read_color_fx(process, address):
    container = typed(process, address, 0xF8, "color_container")
    start, end = struct.unpack_from("<QQ", container, 0xE8)
    if end - start != 6 * POINTER.size:
        raise ValueError("The Color FX units cannot be assigned clearly.")
    units = struct.unpack("<6Q", process.read(start, end - start))
    if len(set(units)) != len(units):
        raise ValueError("Duplicate Color FX units in Rekordbox.")
    values = []
    for index, unit_address in enumerate(units):
        unit = typed(process, unit_address, 0x90, "color_unit")
        first, last = struct.unpack_from("<QQ", unit, 0x80)
        if last - first != POINTER.size:
            raise ValueError("Unexpected Color FX layers in Rekordbox.")
        layer = typed(process, pointer(process.read(first, POINTER.size)), 0xF0, "color_layer")
        values.append({"unit": index + 1, "parameter_1": normalized(layer, 0xE8, 1),
                       "parameter_2": normalized(layer, 0xEC, 1)})
    return values


def read_mixer(process, address, color_fx=None):
    mixer, graphs = mixer_graphs(process, address)
    channels = []
    for index, graph_address in enumerate(graphs[:2]):
        graph = typed(process, graph_address, 0x448, "graph")
        eq_iso = typed(process, pointer(graph, 0x430), 0x50, "eq_iso")
        eq = typed(process, pointer(eq_iso, 0x30), 0x3C, "eq_nxs2")
        trim = typed(process, pointer(graph, 0x428), 0x24, "trim")
        fader = typed(process, pointer(graph, 0x440), 0x34, "fader")
        if (struct.unpack_from("<I", trim, 0x1C)[0] != index
                or struct.unpack_from("<I", fader, 0x1C)[0] != index):
            raise ValueError("The Rekordbox mixer objects belong to different channels.")
        channels.append({
            "channel": index + 1,
            "eq_high": normalized(eq, 0x20, 255),
            "eq_mid": normalized(eq, 0x2C, 255),
            "eq_low": normalized(eq, 0x38, 255),
            "gain": normalized(trim, 0x20, 255),
            "channel_fader": normalized(fader, 0x30, 1023),
        })
    cross = pointer(process.read(pointer(mixer, 0x2C8) + 0x410, POINTER.size))
    cross_data = typed(process, cross, 0x44, "cross")
    if mixer_graphs(process, address)[1] != graphs:
        raise ValueError("Rekordbox replaced the mixer channels during the measurement.")
    result = {"input_channels": channels, "crossfader": normalized(cross_data, 0x40, 255)}
    if color_fx is not None:
        try:
            result["color_fx_units"] = read_color_fx(process, color_fx)
        except (OSError, ValueError):
            result["color_fx_units"] = None
    return result


def capture_checkpoint(process, sources, log, detail):
    before = perf_counter()
    try:
        process.ensure_alive()
        observed = read_mixer(process, *sources)
    except (OSError, ValueError) as error:
        result = {"checkpoint": detail, "positions": None, "error": describe(error)}
    else:
        result = {"checkpoint": detail, "positions": observed}
    log.mark("mixer_probe_engine", timestamp=(before + perf_counter()) / 2, detail=json.dumps(result))


def locate_mixer(process):
    # Match the exact MSVC vtable in committed private, writable pages. Only
    # candidate objects with two typed channels and the crossfader are retained.
    query = _function(C.WinDLL("kernel32", use_last_error=True), "VirtualQueryEx", C.c_size_t,
                      W.HANDLE, C.c_void_p, C.POINTER(Region), C.c_size_t)
    searches = (("mixer", read_mixer, []), ("color_container", read_color_fx, []))
    targets = [(POINTER.pack(vtable(process, name)), reader, matches) for name, reader, matches in searches]
    deadline = perf_counter() + 15
    region, cursor, scanned = Region(), 0, 0
    block_size = 1024 * 1024
    while query(process.handle, cursor, C.byref(region), C.sizeof(region)):
        base = region.base or 0
        cursor = base + region.size
        if region.state != 0x1000 or region.kind != 0x20000 or region.protect != 0x04:
            continue
        for at in range(base, cursor, block_size):
            length = min(block_size, cursor - at)
            scanned += length
            if scanned > 2 * 1024**3 or perf_counter() >= deadline:
                raise ValueError("Search limit for the read-only mixer access reached.")
            try:
                data = process.read(at, length)
            except (OSError, ValueError):
                continue
            for target, reader, matches in targets:
                start = data.find(target)
                while start >= 0:
                    candidate = at + start
                    if candidate % POINTER.size == 0:
                        try:
                            reader(process, candidate)
                        except (OSError, ValueError):
                            pass
                        else:
                            matches.append(candidate)
                    start = data.find(target, start + 1)
    mixers, colors = (matches for _, _, matches in searches)
    if len(mixers) != 1:
        raise ValueError(f"Exactly one four-channel mixer expected. Found: {len(mixers)}.")
    return mixers[0], colors[0] if len(colors) == 1 else None
