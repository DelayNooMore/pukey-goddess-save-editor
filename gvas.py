"""Read, edit and write Unreal Engine GVAS save files as used by this game (UE 5.8.4).

Layout verified by byte-identical round trips of both save files:

header:
  "GVAS", i32 saveVersion, i32 pkgVersion, i32 ue5Version,
  u16 major, u16 minor, u16 patch, u32 changelist, FString branch,
  i32 cvFormat, i32 cvCount, cvCount * (guid16 + i32), FString className
body:
  u8 0, property tags until a tag named "None", then i32 0.
  A nested struct value (struct property, or struct element of an array/map) is
  property tags up to a bare "None" with nothing after it.
property tag:
  FName name, FName type, i32 innerCount,
  innerCount * name-chain (FName + i32 more, repeated while more != 0),
  i32 size of the value, u8 flags, value
flags: 0x01 array index (i32 follows), 0x02 property guid (16 bytes follow),
       0x08 binary/native struct body, 0x10 bool value
value:
  bool: none (value lives in flags)
  int/float/double: little-endian scalar
  name/enum/string: FString
  array: i32 count + count * elements
  map: i32 0, i32 count + count * (key, value)
  struct: native body of `size` bytes, or nested property tags up to "None"

The header is kept verbatim; only the property tree is ever re-encoded.

Copyright (c) 2026 DelayNooMore
SPDX-License-Identifier: CC-BY-NC-4.0
"""

import os
import shutil
import struct
import uuid
from datetime import datetime, timedelta

# type name -> (struct format, minimum, maximum); None means no range check
SCALAR = {
    "IntProperty": ("<i", -(2**31), 2**31 - 1),
    "Int64Property": ("<q", -(2**63), 2**63 - 1),
    "Int16Property": ("<h", -(2**15), 2**15 - 1),
    "Int8Property": ("<b", -128, 127),
    "UInt32Property": ("<I", 0, 2**32 - 1),
    "UInt64Property": ("<Q", 0, 2**64 - 1),
    "UInt16Property": ("<H", 0, 2**16 - 1),
    "FloatProperty": ("<f", None, None),
    "DoubleProperty": ("<d", None, None),
}
INT_TYPES = tuple(t for t in SCALAR if t not in ("FloatProperty", "DoubleProperty"))
FLOAT_TYPES = ("FloatProperty", "DoubleProperty")
STRINGS = ("NameProperty", "StrProperty", "EnumProperty")
BOOL_FLAGS = 0x10

NATIVE_SIZES = {
    "DateTime": 8, "Timespan": 8, "Guid": 16, "Vector": 24, "Vector2D": 16, "Rotator": 24,
    "Quat": 32, "LinearColor": 16, "IntPoint": 8, "Color": 4, "FrameNumber": 4,
}

EPOCH = datetime(1, 1, 1)


class SaveError(Exception):
    """Raised when a file cannot be parsed or a value is not acceptable."""


class Node:
    """A property, or one element of an array/map."""

    def __init__(self, name, type, chains=None, flags=0, **extra):
        self.name = name
        self.type = type
        self.chains = chains or []
        self.flags = flags
        self.index = None        # array index stored in the tag (flag 0x01)
        self.guid = None
        self.value = None
        self.children = None     # list[Node] for arrays and structs, list[(key, value)] for maps
        self.count = None
        self.pad = None
        self.struct = None
        self.raw = None          # bytes of a natively serialized struct
        self.parsed = False
        self.modified = False
        self.start = None
        self.value_start = None
        self.container = None    # array/map node this element belongs to
        self.position = None     # index within that container
        self.parent = None       # struct or container node one level up
        for key, value in extra.items():
            setattr(self, key, value)


def struct_name(chain):
    """A chain is a type name; for structs it continues with the struct name."""
    return chain[1] if chain and chain[0] == "StructProperty" else (chain[0] if chain else "")


def element_kind(chain):
    kind = chain[0] if chain else ""
    if kind in INT_TYPES:
        return "int"
    if kind in FLOAT_TYPES:
        return "float"
    if kind in STRINGS:
        return "string"
    if kind in ("BoolProperty", "ByteProperty", "UInt8Property"):
        return "bool"
    if kind == "StructProperty":
        return "struct"
    return "unsupported"


def kind_of(node):
    """Editing category of a node: scalar, bool, string, array, map, struct, native."""
    if node.type in SCALAR:
        return "float" if node.type in FLOAT_TYPES else "int"
    if node.type in STRINGS:
        return "string"
    if node.type == "BoolProperty":
        return "bool"
    if node.type == "ArrayProperty":
        return "array"
    if node.type == "MapProperty":
        return "map"
    if node.type == "StructProperty":
        return "native" if node.flags & 0x08 else "struct"
    return "unsupported"


class Reader:
    def __init__(self, data):
        self.d = data
        self.p = 0

    def take(self, n):
        b = self.d[self.p:self.p + n]
        if len(b) != n:
            raise SaveError(f"数据在偏移 {self.p:#x} 处意外结束")
        self.p += n
        return b

    def unpack(self, fmt):
        return struct.unpack(fmt, self.take(struct.calcsize(fmt)))[0]

    def fstring(self):
        n = self.unpack("<i")
        if n == 0:
            return ""
        if n > 0:
            return self.take(n)[:-1].decode("utf-8", "replace")
        return self.take(-2 * n)[:-2].decode("utf-16-le", "replace")


def enc_fstring(s):
    if not s:
        return struct.pack("<i", 0)
    try:
        raw = s.encode("ascii") + b"\0"
        return struct.pack("<i", len(raw)) + raw
    except UnicodeEncodeError:
        raw = s.encode("utf-16-le") + b"\0\0"
        return struct.pack("<i", -(len(raw) // 2)) + raw


def read_native(r, name, size):
    """Read a natively serialized struct. Returns (value, was_understood)."""
    if name in ("DateTime", "Timespan") and size == 8:
        return r.unpack("<q"), True
    if name == "Guid" and size == 16:
        return str(uuid.UUID(bytes_le=r.take(16))), True
    if name == "Vector" and size == 24:
        return r.unpack("<3d"), True
    if name == "Vector2D" and size == 16:
        return r.unpack("<2d"), True
    if name == "Rotator" and size == 24:
        return r.unpack("<3d"), True
    if name == "Quat" and size == 32:
        return r.unpack("<4d"), True
    if name == "LinearColor" and size == 16:
        return r.unpack("<4f"), True
    if name == "IntPoint" and size == 8:
        return r.unpack("<2i"), True
    if name in ("Color", "FrameNumber") and size == 4:
        return int.from_bytes(r.take(4), "little"), True
    return r.take(size).hex(" "), False


def read_tag(r):
    start = r.p
    name = r.fstring()
    if name == "None":
        return None
    type_ = r.fstring()
    chains = []
    for _ in range(r.unpack("<i")):
        chain = []
        while True:
            chain.append(r.fstring())
            if not r.unpack("<i"):
                break
        chains.append(chain)
    size = r.unpack("<i")
    flags = r.take(1)[0]
    if flags & ~0x1B:
        raise SaveError(f"偏移 {start:#x} 处出现未知的标签标志位 {flags:#x}")
    return Node(
        name=name, type=type_, chains=chains, flags=flags,
        index=r.unpack("<i") if flags & 0x01 else None,
        guid=r.take(16) if flags & 0x02 else None,
        size=size, start=start,
    )


def read_struct(r, node, depth):
    """Read a struct property value of known size (native body or nested tags)."""
    start = r.p
    end = start + node.size
    node.struct = struct_name(node.chains[0] if node.chains else [])
    if node.flags & 0x08:
        node.value, node.parsed = read_native(r, node.struct, node.size)
        node.raw = bytes(r.d[start:r.p])
    else:
        children = []
        while True:
            child = read_property(r, depth + 1)
            if child is None:
                break
            children.append(child)
        node.children = children
    if r.p != end:
        raise SaveError(f"结构体 {node.struct} 占用 {r.p - start} 字节，标签声明 {node.size} 字节")


def read_item(r, chain, depth, label):
    """Read one array/map element described by a name-chain."""
    start = r.p
    kind = chain[0] if chain else ""
    if kind in SCALAR:
        return Node(label, kind, value=r.unpack(SCALAR[kind][0]), start=start, value_start=start)
    if kind in STRINGS:
        return Node(label, kind, value=r.fstring(), start=start, value_start=start)
    if kind in ("BoolProperty", "ByteProperty", "UInt8Property"):
        return Node(label, kind, value=r.take(1)[0], start=start, value_start=start)
    if kind == "StructProperty":
        node = Node(label, "StructProperty", chains=[chain], flags=0, start=start, value_start=start)
        node.struct = struct_name(chain)
        native = NATIVE_SIZES.get(node.struct)
        if native is not None:
            node.flags = 0x08
            node.value, node.parsed = read_native(r, node.struct, native)
            node.raw = bytes(r.d[start:r.p])
        else:
            children = []
            while True:
                child = read_property(r, depth + 1)
                if child is None:
                    break
                children.append(child)
            node.children = children
        return node
    raise SaveError(f"不支持的元素类型 {chain}")


def read_property(r, depth):
    tag = read_tag(r)
    if tag is None:
        return None
    tag.value_start = r.p
    start = r.p
    type_ = tag.type
    if type_ == "BoolProperty":
        tag.value = bool(tag.flags & BOOL_FLAGS)
    elif type_ == "StructProperty":
        read_struct(r, tag, depth)
    elif type_ in SCALAR:
        tag.value = r.unpack(SCALAR[type_][0])
    elif type_ in STRINGS:
        tag.value = r.fstring()
    elif type_ == "ByteProperty":
        tag.value = r.fstring() if tag.chains else r.take(1)[0]
    elif type_ == "ArrayProperty":
        tag.count = r.unpack("<i")
        tag.children = [read_item(r, tag.chains[0], depth, "") for _ in range(tag.count)]
    elif type_ == "MapProperty":
        tag.pad = r.unpack("<i")
        tag.count = r.unpack("<i")
        tag.children = []
        for _ in range(tag.count):
            key = read_item(r, tag.chains[0], depth, "key")
            value = read_item(r, tag.chains[1], depth, "value")
            tag.children.append((key, value))
    else:
        raise SaveError(f"不支持的属性类型 {type_}（字段 {tag.name}，偏移 {tag.start:#x}）")
    consumed = r.p - start
    if consumed != tag.size:
        raise SaveError(f"字段 {tag.name} 实际占用 {consumed} 字节，标签声明 {tag.size} 字节")
    return tag


def link(children, owner):
    """Record which container each element belongs to and at which position."""
    for position, item in enumerate(children):
        item.container = owner
        item.position = position


def finish_links(node, parent=None):
    """Record each node's parent, and each element's container and position."""
    node.parent = parent
    if node.type == "ArrayProperty":
        link(node.children, node)
        for item in node.children:
            finish_links(item, node)
    elif node.type == "MapProperty":
        for key, value in node.children:
            link([key, value], node)
            finish_links(key, node)
            finish_links(value, node)
    elif node.type == "StructProperty" and node.children:
        for child in node.children:
            finish_links(child, node)


def path_of(node):
    """Readable location of a node, e.g. "SearchState › SoulAssignments [0] › SoulID"."""
    parts = []
    while node is not None:
        if node.container is not None:
            parts.append(f"{node.container.name} [{node.position}]")
            node = node.container.parent
        else:
            parts.append(node.name)
            node = node.parent
    return " › ".join(reversed(parts))


def enc_scalar(type_, value):
    return struct.pack(SCALAR[type_][0], value)


def enc_item(node):
    if node.type in SCALAR:
        return enc_scalar(node.type, node.value)
    if node.type in STRINGS:
        return enc_fstring(node.value)
    if node.type in ("BoolProperty", "ByteProperty", "UInt8Property"):
        return bytes([node.value])
    if node.type == "StructProperty":
        return enc_struct(node)
    raise SaveError(f"无法写入元素类型 {node.type}")


def enc_struct(node):
    if node.flags & 0x08:
        return node.raw
    # Nested structs end with a bare "None"; only the top-level object adds i32 0.
    return b"".join(enc_property(c) for c in node.children) + enc_fstring("None")


def enc_value(node):
    type_ = node.type
    if type_ == "BoolProperty":
        return b""
    if type_ == "StructProperty":
        return enc_struct(node)
    if type_ in SCALAR:
        return enc_scalar(type_, node.value)
    if type_ in STRINGS:
        return enc_fstring(node.value)
    if type_ == "ByteProperty":
        return enc_fstring(node.value) if node.chains else bytes([node.value])
    if type_ == "ArrayProperty":
        return struct.pack("<i", len(node.children)) + b"".join(enc_item(c) for c in node.children)
    if type_ == "MapProperty":
        return (struct.pack("<ii", node.pad, len(node.children))
                + b"".join(enc_item(k) + enc_item(v) for k, v in node.children))
    raise SaveError(f"无法写入属性类型 {type_}（字段 {node.name}）")


def enc_property(node):
    value = enc_value(node)
    flags = node.flags & ~BOOL_FLAGS
    if node.type == "BoolProperty" and node.value:
        flags |= BOOL_FLAGS
    out = enc_fstring(node.name) + enc_fstring(node.type) + struct.pack("<i", len(node.chains))
    for chain in node.chains:
        for i, name in enumerate(chain):
            out += enc_fstring(name) + struct.pack("<i", int(i < len(chain) - 1))
    out += struct.pack("<i", len(value)) + bytes([flags])
    if flags & 0x01:
        out += struct.pack("<i", node.index)
    if flags & 0x02:
        out += node.guid
    return out + value


def parse_text(node, text):
    """Turn user input into a value for this node. Raises SaveError if invalid."""
    kind = kind_of(node)
    if kind == "bool":
        word = str(text).strip().lower()
        if word in ("true", "1", "是", "开", "yes", "on"):
            return True
        if word in ("false", "0", "否", "关", "no", "off", ""):
            return False
        raise SaveError(f"布尔值只能填 True/False，收到：{text!r}")
    if kind == "int":
        try:
            value = int(str(text).strip(), 0)
        except ValueError:
            raise SaveError(f"需要整数，收到：{text!r}") from None
        low, high = SCALAR[node.type][1], SCALAR[node.type][2]
        if not low <= value <= high:
            raise SaveError(f"{node.type} 的取值范围是 {low} 到 {high}，收到：{value}")
        return value
    if kind == "float":
        try:
            return float(text)
        except ValueError:
            raise SaveError(f"需要数字，收到：{text!r}") from None
    if kind == "string":
        if "\x00" in str(text):
            raise SaveError("文本里不能包含空字符")
        return str(text)
    raise SaveError("这个字段不能修改")


def set_value(node, text):
    """Set a node from user text; elements of bool/byte arrays are stored as 0/1."""
    value = parse_text(node, text)
    # A bool stored inside an array or map is a plain 0/1 byte, not a tag flag.
    if node.type == "BoolProperty" and node.container is not None:
        value = 1 if value else 0
    node.value = value
    node.modified = True


def add_element(array, text):
    """Append one scalar/string element to an array. Returns the new element."""
    chain = array.chains[0]
    kind = element_kind(chain)
    if kind in ("struct", "unsupported"):
        raise SaveError("这种数组（结构体数组）不支持添加元素")
    item = Node("", chain[0])
    item.value = parse_text(item, text)
    if kind == "bool":
        item.value = 1 if item.value else 0
    array.children.append(item)
    link(array.children, array)
    array.modified = True
    return item


def add_pair(mapping, key_text, value_text):
    """Append one key/value pair to a map. Returns (key, value)."""
    key = Node("key", mapping.chains[0][0])
    value = Node("value", mapping.chains[1][0])
    if element_kind(mapping.chains[0]) == "struct" or element_kind(mapping.chains[1]) == "struct":
        raise SaveError("这种映射（含结构体）不支持添加")
    key.value = parse_text(key, key_text)
    value.value = parse_text(value, value_text)
    # Bools stored inside an array or map are plain 0/1 bytes, not tag flags.
    for item in (key, value):
        if item.type == "BoolProperty":
            item.value = 1 if item.value else 0
    for existing, _ in mapping.children:
        if existing.value == key.value:
            raise SaveError(f"键 {key.value!r} 已经存在")
    mapping.children.append((key, value))
    mapping.modified = True
    link([k for k, _ in mapping.children], mapping)
    link([v for _, v in mapping.children], mapping)
    return key, value


def remove(node):
    """Remove an array element or a map entry from its container."""
    owner = node.container
    if owner is None:
        raise SaveError("这个字段不能删除")
    if owner.type == "ArrayProperty":
        if node.type == "StructProperty":
            raise SaveError("结构体数组的元素不支持删除")
        owner.children.remove(node)
        link(owner.children, owner)
    elif owner.type == "MapProperty":
        owner.children.pop(node.position)
        link([k for k, _ in owner.children], owner)
        link([v for _, v in owner.children], owner)
    else:
        raise SaveError("这个字段不能删除")
    owner.modified = True


def walk(roots):
    """Yield every node in the tree, array/map elements included."""
    for node in roots:
        yield node
        if node.children:
            if node.type == "MapProperty":
                for key, value in node.children:
                    yield key
                    yield from walk([value])
            else:
                yield from walk(node.children)


def display_value(node):
    """Human readable value of a scalar/native node."""
    if node.type == "BoolProperty" and node.container is not None:
        return bool(node.value)
    if node.type == "StructProperty" and node.parsed:
        if node.struct in ("DateTime", "Timespan"):
            ticks = node.value
            try:
                return (EPOCH + timedelta(microseconds=ticks // 10)).strftime("%Y-%m-%d %H:%M:%S")
            except (OverflowError, OSError):
                return str(ticks)
        if node.struct in ("Vector", "Vector2D", "Rotator", "Quat", "LinearColor", "IntPoint"):
            return tuple(round(v, 4) for v in node.value)
    return node.value


class SaveFile:
    def __init__(self, data):
        self.raw = bytes(data)
        self.header = b""
        self.body_start = 0
        self.class_name = ""
        self.roots = []
        self._parse()

    @classmethod
    def load(cls, path):
        with open(path, "rb") as f:
            return cls(f.read())

    def _parse(self):
        r = Reader(self.raw)
        if r.take(4) != b"GVAS":
            raise SaveError("不是虚幻引擎的 GVAS 存档文件")
        r.take(12)                           # three version numbers
        r.take(10)                           # engine version
        r.fstring()                          # engine branch
        r.take(4)                            # custom version format
        r.take(r.unpack("<i") * 20)          # custom versions (guid + version each)
        self.class_name = r.fstring()
        if r.take(1)[0]:
            raise SaveError("类名之后出现了预期之外的字节")
        self.body_start = r.p
        roots = []
        while True:
            node = read_property(r, 0)
            if node is None:
                break
            roots.append(node)
        tail = r.unpack("<i")
        if r.p != len(self.raw) or tail:
            raise SaveError(f"文件末尾有 {len(self.raw) - r.p} 字节无法解释")
        self.roots = roots
        self.header = self.raw[:self.body_start]
        for node in roots:
            finish_links(node)

    def find(self, path):
        """Look a node up by "/"-separated names, e.g. "SearchState/PlayerAlcohol"."""
        node = None
        roots = self.roots
        for part in path.split("/"):
            node = next((n for n in roots if n.name == part), None)
            if node is None:
                return None
            roots = node.children or []
        return node

    def to_bytes(self):
        return self.header + b"".join(enc_property(n) for n in self.roots) + enc_fstring("None") + struct.pack("<i", 0)

    def save(self, path, backup_dir=None):
        """Validate, back up the current file, then replace it atomically.

        Returns the path of the backup that was written, or None.
        """
        data = self.to_bytes()
        if SaveFile(data).to_bytes() != data:
            raise SaveError("重新编码后的存档无法原样读回，已取消保存")
        backup = None
        if backup_dir and os.path.isfile(path):
            os.makedirs(backup_dir, exist_ok=True)
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            backup = os.path.join(backup_dir, f"{os.path.splitext(os.path.basename(path))[0]}_{stamp}.sav")
            shutil.copy2(path, backup)
        tmp = path + ".tmp"
        try:
            with open(tmp, "wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, path)
        except OSError as e:
            if os.path.exists(tmp):
                os.remove(tmp)
            raise SaveError(f"写入失败：{e}") from None
        self.raw = data
        for node in walk(self.roots):
            node.modified = False
        return backup


def describe(doc):
    """Plain-text listing of every field of a document, one line each."""
    lines = []

    def emit(node, pad, label=None):
        label = node.name if label is None else label
        kind = kind_of(node)
        if kind == "array":
            lines.append(f"{pad}{label}: {len(node.children)} 个元素")
            for position, child in enumerate(node.children):
                emit(child, pad + "    ", f"[{position}]")
        elif kind == "map":
            lines.append(f"{pad}{label}: {len(node.children)} 项")
            for position, (key, value) in enumerate(node.children):
                if kind_of(value) == "struct":
                    emit(value, pad + "    ", f"[{position}] 键 {display_value(key)!r}")
                else:
                    lines.append(f"{pad}    [{position}] {display_value(key)!r} -> {display_value(value)!r}")
        elif kind == "struct":
            lines.append(f"{pad}{label}:（结构体）")
            for child in node.children:
                emit(child, pad + "    ")
        else:
            lines.append(f"{pad}{label} ({node.type}) = {display_value(node)!r}")

    for node in doc.roots:
        emit(node, "")
    return lines


if __name__ == "__main__":
    import sys

    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    for arg in sys.argv[1:]:
        if arg.startswith("--"):
            continue
        try:
            document = SaveFile.load(arg)
        except (SaveError, OSError) as e:
            print(f"{arg}: {e}")
            continue
        print(f"===== {arg} ({len(document.raw)} bytes) =====")
        print("\n".join(describe(document)))
        if "--check" in sys.argv:
            same = document.to_bytes() == document.raw
            print("[CHECK] " + ("byte-identical round trip" if same else "DIFFERS from the original"))
