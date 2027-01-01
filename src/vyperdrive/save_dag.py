from __future__ import annotations

import json
import os
import time
import uuid
import zlib
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal

import numpy as np

NodeType = Literal["manual", "auto", "death", "keyframe"]
KEYFRAME_INTERVAL = 8

def _init_codec():
    try:
        from compression import zstd as _cz
        return (lambda b: _cz.compress(b, level=3)), _cz.decompress, 'zst', 'compression.zstd'
    except Exception:
        try:
            import zstandard as _zs
            _c = _zs.ZstdCompressor(level=3)
            _d = _zs.ZstdDecompressor()
            return _c.compress, _d.decompress, 'zst', 'zstandard'
        except Exception:
            return (lambda b: zlib.compress(b, level=1)), zlib.decompress, 'zlib', 'zlib'

_COMP, _DECOMP, _EXT, CODEC_NAME = _init_codec()

def _unwrap_state(raw: bytes) -> tuple[bytes, str, int]:
    outer_z = False
    data = raw
    if len(data) >= 2 and data[0] == 0x78 and data[1] in (0x01, 0x9C, 0xDA):
        try:
            data = zlib.decompress(data)
            outer_z = True
        except Exception:
            return raw, 'raw', 0
    if len(data) >= 11 and data[0] == 1 and data[9] == 0x78:
        exp_len = int.from_bytes(data[1:5], 'little')
        csz = int.from_bytes(data[5:9], 'little')
        if csz > 0 and 9 + csz <= len(data):
            try:
                flat = zlib.decompress(data[9 : 9 + csz])
                if len(flat) == exp_len:
                    return flat, ('mesen_z' if outer_z else 'mesen'), len(data)
            except Exception:
                pass
    return raw, 'raw', 0

def _rewrap_state(flat: bytes, fmt: str, env_len: int) -> bytes:
    if fmt == 'raw':
        return flat
    z = zlib.compress(flat, level=1)
    if env_len > 0 and (9 + len(z)) > env_len:
        z = zlib.compress(flat, level=6)
    inner = bytes([1]) + len(flat).to_bytes(4, 'little') + len(z).to_bytes(4, 'little') + z
    if env_len > len(inner):
        inner = inner + bytes(env_len - len(inner))
    return zlib.compress(inner, level=0) if fmt == 'mesen_z' else inner


@dataclass
class SaveNode:
    node_id: str
    parent_id: str | None
    node_type: NodeType
    stage_id: str
    world_pos: tuple[int, int]
    timestamp: float
    is_keyframe: bool
    chain_depth: int
    raw_size: int
    stored_size: int
    state_file: str
    label: str = ""
    thumb_file: str | None = None
    wram_stats: dict[str, Any] = field(default_factory=dict)
    pinned: bool = False
    state_fmt: str = 'raw'
    env_len: int = 0


class SaveStateDAG:
    """Git-style Directed Acyclic Graph for libretro save states with bounded XOR deltas."""

    def __init__(self, storage_dir: str | Path, rom_sha1: str) -> None:
        self.root = Path(storage_dir) / rom_sha1
        self.blobs_dir = self.root / "blobs"
        self.manifest_path = self.root / "dag_manifest.json"
        self.blobs_dir.mkdir(parents=True, exist_ok=True)
        self.rom_sha1 = rom_sha1
        self.head_id: str | None = None
        self.nodes: dict[str, SaveNode] = {}
        self._state_cache: dict[str, bytes] = {}
        self._load_manifest()

    def commit(
        self,
        raw_state: bytes | bytearray | memoryview,
        stage_id: str | int,
        world_pos: tuple[int, int],
        node_type: NodeType = 'manual',
        label: str = '',
        wram_stats: dict[str, Any] | None = None,
        thumb_bytes: bytes | None = None,
    ) -> SaveNode:
        flat, sfmt, env_len = _unwrap_state(bytes(raw_state))
        sid = str(stage_id)
        node_id = f'n_{uuid.uuid4().hex[:8]}'
        parent_id = self.head_id
        parent_node = self.nodes.get(parent_id) if parent_id else None
        stage_changed = parent_node is not None and (not parent_node.stage_id == sid)
        fmt_changed = parent_node is not None and (not parent_node.state_fmt == sfmt)
        chain_depth = 0 if (parent_node is None or stage_changed or fmt_changed) else parent_node.chain_depth + 1
        is_keyframe = (parent_node is None) or stage_changed or fmt_changed or (chain_depth >= KEYFRAME_INTERVAL)
        if is_keyframe:
            chain_depth = 0
            payload = _COMP(flat)
            ext = f'kf.{_EXT}'
        else:
            assert parent_id is not None
            parent_flat = self.checkout_bytes(parent_id)
            payload = _COMP(self._xor_diff(parent_flat, flat))
            ext = f'xd.{_EXT}'
        blob_name = f'{node_id}.{ext}'
        self._atomic_write(self.blobs_dir / blob_name, payload)
        thumb_name: str | None = None
        if thumb_bytes is not None:
            thumb_name = f'{node_id}.png'
            self._atomic_write(self.blobs_dir / thumb_name, thumb_bytes)
        node = SaveNode(
            node_id=node_id,
            parent_id=parent_id,
            node_type=node_type,
            stage_id=sid,
            world_pos=(int(world_pos[0]), int(world_pos[1])),
            timestamp=time.time(),
            is_keyframe=is_keyframe,
            chain_depth=chain_depth,
            raw_size=len(flat),
            stored_size=len(payload),
            state_file=blob_name,
            label=label,
            thumb_file=thumb_name,
            wram_stats=wram_stats or {},
            state_fmt=sfmt,
            env_len=env_len,
        )
        self.nodes[node_id] = node
        self.head_id = node_id
        self._cache_put(node_id, flat)
        self._save_manifest()
        return node

    def checkout(self, node_id: str) -> bytes:
        if node_id not in self.nodes:
            raise KeyError(f'Unknown save node: {node_id}')
        node = self.nodes[node_id]
        flat = self.checkout_bytes(node_id)
        self.head_id = node_id
        self._save_manifest()
        return _rewrap_state(flat, node.state_fmt, node.env_len)

    def checkout_core_bytes(self, node_id: str) -> bytes:
        node = self.nodes[node_id]
        return _rewrap_state(self.checkout_bytes(node_id), node.state_fmt, node.env_len)

    def checkout_bytes(self, node_id: str) -> bytes:
        if node_id in self._state_cache:
            data = self._state_cache.pop(node_id)
            self._state_cache[node_id] = data
            return data
        lineage: list[SaveNode] = []
        curr_id: str | None = node_id
        base_bytes: bytes | None = None
        while curr_id is not None:
            if curr_id in self._state_cache:
                base_bytes = self._state_cache.pop(curr_id)
                self._state_cache[curr_id] = base_bytes
                break
            node = self.nodes[curr_id]
            lineage.append(node)
            if node.is_keyframe:
                break
            curr_id = node.parent_id
        for node in reversed(lineage):
            raw_blob = (self.blobs_dir / node.state_file).read_bytes()
            decompressed = zlib.decompress(raw_blob) if node.state_file.endswith('.zlib') else _DECOMP(raw_blob)
            if node.is_keyframe:
                base_bytes = decompressed
            else:
                assert base_bytes is not None
                base_bytes = self._xor_apply(base_bytes, decompressed)
            self._cache_put(node.node_id, base_bytes)
        assert base_bytes is not None
        return base_bytes

    def _propagate_depth(self, start_node: SaveNode) -> None:
        q = [start_node]
        while q:
            parent = q.pop(0)
            for ch in self.nodes.values():
                if ch.parent_id == parent.node_id and (not ch.is_keyframe):
                    new_d = parent.chain_depth + 1
                    if new_d >= KEYFRAME_INTERVAL:
                        ch_bytes = self.checkout_bytes(ch.node_id)
                        payload = _COMP(ch_bytes)
                        new_blob = f'{ch.node_id}.kf.{_EXT}'
                        old_blob = self.blobs_dir / ch.state_file
                        self._atomic_write(self.blobs_dir / new_blob, payload)
                        if (not old_blob.name == new_blob) and old_blob.exists():
                            old_blob.unlink()
                        ch.state_file = new_blob
                        ch.stored_size = len(payload)
                        ch.is_keyframe = True
                        ch.chain_depth = 0
                    else:
                        ch.chain_depth = new_d
                    q.append(ch)

    def delete_node(self, node_id: str, force: bool = False) -> None:
        if node_id not in self.nodes:
            return
        target = self.nodes[node_id]
        if target.pinned and (not force):
            return
        grandparent_id = target.parent_id
        grandparent = self.nodes.get(grandparent_id) if grandparent_id else None
        children = [n for n in self.nodes.values() if n.parent_id == node_id]
        for child in children:
            child_bytes = self.checkout_bytes(child.node_id)
            old_blob = self.blobs_dir / child.state_file
            stage_changed = grandparent is not None and (not grandparent.stage_id == child.stage_id)
            fmt_changed = grandparent is not None and (not grandparent.state_fmt == child.state_fmt)
            new_depth = 0 if (grandparent is None or stage_changed or fmt_changed) else grandparent.chain_depth + 1
            make_kf = (grandparent is None) or stage_changed or fmt_changed or (new_depth >= KEYFRAME_INTERVAL)
            if make_kf:
                payload = _COMP(child_bytes)
                new_blob = f'{child.node_id}.kf.{_EXT}'
                child.is_keyframe = True
                child.chain_depth = 0
            else:
                assert grandparent_id is not None
                gp_bytes = self.checkout_bytes(grandparent_id)
                payload = _COMP(self._xor_diff(gp_bytes, child_bytes))
                new_blob = f'{child.node_id}.xd.{_EXT}'
                child.is_keyframe = False
                child.chain_depth = new_depth
            self._atomic_write(self.blobs_dir / new_blob, payload)
            if (not old_blob.name == new_blob) and old_blob.exists():
                old_blob.unlink()
            child.parent_id = grandparent_id
            child.state_file = new_blob
            child.stored_size = len(payload)
            self._propagate_depth(child)
        if self.head_id == node_id:
            self.head_id = grandparent_id
        (self.blobs_dir / target.state_file).unlink(missing_ok=True)
        if target.thumb_file:
            (self.blobs_dir / target.thumb_file).unlink(missing_ok=True)
        self._state_cache.pop(node_id, None)
        del self.nodes[node_id]
        self._save_manifest()

    def rename_node(self, node_id: str, label: str) -> None:
        if node_id in self.nodes:
            self.nodes[node_id].label = label
            self._save_manifest()

    def set_pinned(self, node_id: str, pinned: bool) -> None:
        if node_id in self.nodes:
            self.nodes[node_id].pinned = bool(pinned)
            self._save_manifest()

    def prune_branch(self, node_id: str, force: bool = False) -> int:
        if node_id not in self.nodes:
            return 0
        to_del: list[str] = []
        stack = [node_id]
        while stack:
            cur = stack.pop()
            to_del.append(cur)
            for n in self.nodes.values():
                if n.parent_id == cur:
                    stack.append(n.node_id)
        if (not force) and any(self.nodes[k].pinned for k in to_del):
            return 0
        fallback_head = self.nodes[node_id].parent_id
        for k in to_del:
            node = self.nodes.pop(k)
            (self.blobs_dir / node.state_file).unlink(missing_ok=True)
            if node.thumb_file:
                (self.blobs_dir / node.thumb_file).unlink(missing_ok=True)
            self._state_cache.pop(k, None)
        if self.head_id in to_del:
            self.head_id = fallback_head
        self._save_manifest()
        return len(to_del)

    def extract_wram(self, node_id: str) -> bytes | None:
        flat = self.checkout_bytes(node_id)
        pos = flat.find(b'workRam' + bytes(1))
        if pos >= 0:
            for k in range(pos + 8, min(len(flat) - 4, pos + 20)):
                if int.from_bytes(flat[k : k + 4], 'little') == 0x20000:
                    return flat[k + 4 : k + 4 + 0x20000]
        return None

    def wram_diff(self, node_a: str, node_b: str, limit: int = 32) -> list[tuple[int, int, int]]:
        wa = self.extract_wram(node_a)
        wb = self.extract_wram(node_b)
        if wa is None or wb is None:
            return []
        n = min(len(wa), len(wb))
        return [(i, wa[i], wb[i]) for i in range(n) if not wa[i] == wb[i]][:limit]

    def nodes_for_stage(self, stage_id: str | int) -> list[SaveNode]:
        sid = str(stage_id)
        return [n for n in self.nodes.values() if n.stage_id == sid]

    def active_lineage_ids(self) -> set[str]:
        ids: set[str] = set()
        curr = self.head_id
        while curr and curr in self.nodes:
            ids.add(curr)
            curr = self.nodes[curr].parent_id
        return ids

    @staticmethod
    def _xor_diff(base: bytes, target: bytes) -> bytes:
        a = np.frombuffer(base, dtype=np.uint8)
        b = np.frombuffer(target, dtype=np.uint8)
        if len(a) == len(b):
            return bytes([0]) + np.bitwise_xor(a, b).tobytes()
        min_len = min(len(a), len(b))
        head_xor = np.bitwise_xor(a[:min_len], b[:min_len]).tobytes()
        tail = b[min_len:].tobytes() if len(b) > min_len else b''
        return bytes([1]) + len(b).to_bytes(4, 'little') + head_xor + tail

    @staticmethod
    def _xor_apply(base: bytes, delta: bytes) -> bytes:
        a = np.frombuffer(base, dtype=np.uint8)
        if delta[0] == 0:
            return np.bitwise_xor(a, np.frombuffer(delta[1:], dtype=np.uint8)).tobytes()
        target_len = int.from_bytes(delta[1:5], 'little')
        min_len = min(len(a), target_len)
        d_head = np.frombuffer(delta[5 : 5 + min_len], dtype=np.uint8)
        head = np.bitwise_xor(a[:min_len], d_head).tobytes()
        tail = delta[5 + min_len :] if target_len > min_len else b''
        return head + tail

    def _cache_put(self, node_id: str, data: bytes) -> None:
        if len(self._state_cache) >= 16:
            del self._state_cache[next(iter(self._state_cache))]
        self._state_cache[node_id] = data

    @staticmethod
    def _atomic_write(path: Path, data: bytes) -> None:
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_bytes(data)
        os.replace(tmp, path)

    def _save_manifest(self) -> None:
        payload = {
            "rom_sha1": self.rom_sha1,
            "head_id": self.head_id,
            "nodes": {nid: asdict(node) for nid, node in self.nodes.items()},
        }
        self._atomic_write(self.manifest_path, json.dumps(payload, indent=2).encode("utf-8"))

    def _load_manifest(self) -> None:
        if not self.manifest_path.exists():
            return
        try:
            data = json.loads(self.manifest_path.read_text('utf-8'))
        except Exception:
            self.manifest_path.replace(self.manifest_path.with_suffix('.json.bak'))
            return
        valid_keys = set(SaveNode.__dataclass_fields__.keys())
        for nid, raw in data.get('nodes', {}).items():
            clean = {k: v for k, v in raw.items() if k in valid_keys}
            clean['world_pos'] = tuple(clean['world_pos'])
            self.nodes[nid] = SaveNode(**clean)
        hid = data.get('head_id')
        self.head_id = hid if hid in self.nodes else None
