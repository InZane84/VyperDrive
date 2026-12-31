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
        stage_id: str,
        world_pos: tuple[int, int],
        node_type: NodeType = "manual",
        label: str = "",
        wram_stats: dict[str, Any] | None = None,
        thumb_bytes: bytes | None = None,
    ) -> SaveNode:
        raw_bytes = bytes(raw_state)
        node_id = f"n_{uuid.uuid4().hex[:8]}"
        parent_id = self.head_id
        parent_node = self.nodes.get(parent_id) if parent_id else None

        stage_changed = parent_node is not None and parent_node.stage_id != stage_id
        chain_depth = 0 if (parent_node is None or stage_changed) else parent_node.chain_depth + 1
        is_keyframe = (parent_node is None) or stage_changed or (chain_depth >= KEYFRAME_INTERVAL)
        if is_keyframe:
            chain_depth = 0

        if is_keyframe:
            payload = zlib.compress(raw_bytes, level=6)
            ext = "kf.zst"
        else:
            assert parent_id is not None
            parent_bytes = self.checkout_bytes(parent_id)
            payload = zlib.compress(self._xor_diff(parent_bytes, raw_bytes), level=6)
            ext = "xd.zst"

        blob_name = f"{node_id}.{ext}"
        self._atomic_write(self.blobs_dir / blob_name, payload)

        thumb_name: str | None = None
        if thumb_bytes is not None:
            thumb_name = f"{node_id}.png"
            self._atomic_write(self.blobs_dir / thumb_name, thumb_bytes)

        node = SaveNode(
            node_id=node_id,
            parent_id=parent_id,
            node_type=node_type,
            stage_id=stage_id,
            world_pos=(int(world_pos[0]), int(world_pos[1])),
            timestamp=time.time(),
            is_keyframe=is_keyframe,
            chain_depth=chain_depth,
            raw_size=len(raw_bytes),
            stored_size=len(payload),
            state_file=blob_name,
            label=label,
            thumb_file=thumb_name,
            wram_stats=wram_stats or {},
        )
        self.nodes[node_id] = node
        self.head_id = node_id
        self._cache_put(node_id, raw_bytes)
        self._save_manifest()
        return node

    def checkout(self, node_id: str) -> bytes:
        if node_id not in self.nodes:
            raise KeyError(f"Unknown save node: {node_id}")
        raw_bytes = self.checkout_bytes(node_id)
        self.head_id = node_id
        self._save_manifest()
        return raw_bytes

    def checkout_bytes(self, node_id: str) -> bytes:
        if node_id in self._state_cache:
            return self._state_cache[node_id]

        lineage: list[SaveNode] = []
        curr_id: str | None = node_id
        base_bytes: bytes | None = None

        while curr_id is not None:
            if curr_id in self._state_cache:
                base_bytes = self._state_cache[curr_id]
                break
            node = self.nodes[curr_id]
            lineage.append(node)
            if node.is_keyframe:
                break
            curr_id = node.parent_id

        for node in reversed(lineage):
            decompressed = zlib.decompress((self.blobs_dir / node.state_file).read_bytes())
            if node.is_keyframe:
                base_bytes = decompressed
            else:
                assert base_bytes is not None
                base_bytes = self._xor_apply(base_bytes, decompressed)
            self._cache_put(node.node_id, base_bytes)

        assert base_bytes is not None
        return base_bytes

    def delete_node(self, node_id: str) -> None:
        """Delete a node and safely rebase any direct child deltas onto its parent."""
        if node_id not in self.nodes:
            return
        target = self.nodes[node_id]
        grandparent_id = target.parent_id
        grandparent = self.nodes.get(grandparent_id) if grandparent_id else None
        children = [n for n in self.nodes.values() if n.parent_id == node_id]

        for child in children:
            child_bytes = self.checkout_bytes(child.node_id)
            old_blob = self.blobs_dir / child.state_file
            stage_changed = grandparent is not None and grandparent.stage_id != child.stage_id
            new_depth = 0 if (grandparent is None or stage_changed) else grandparent.chain_depth + 1
            make_kf = (grandparent is None) or stage_changed or (new_depth >= KEYFRAME_INTERVAL)

            if make_kf:
                payload = zlib.compress(child_bytes, level=6)
                new_blob = f"{child.node_id}.kf.zst"
                child.is_keyframe = True
                child.chain_depth = 0
            else:
                assert grandparent_id is not None
                gp_bytes = self.checkout_bytes(grandparent_id)
                payload = zlib.compress(self._xor_diff(gp_bytes, child_bytes), level=6)
                new_blob = f"{child.node_id}.xd.zst"
                child.is_keyframe = False
                child.chain_depth = new_depth

            self._atomic_write(self.blobs_dir / new_blob, payload)
            if old_blob.name != new_blob and old_blob.exists():
                old_blob.unlink()
            child.parent_id = grandparent_id
            child.state_file = new_blob
            child.stored_size = len(payload)

        if self.head_id == node_id:
            self.head_id = grandparent_id
        (self.blobs_dir / target.state_file).unlink(missing_ok=True)
        if target.thumb_file:
            (self.blobs_dir / target.thumb_file).unlink(missing_ok=True)
        self._state_cache.pop(node_id, None)
        del self.nodes[node_id]
        self._save_manifest()

    def nodes_for_stage(self, stage_id: str) -> list[SaveNode]:
        return [n for n in self.nodes.values() if n.stage_id == stage_id]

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
            return np.bitwise_xor(a, b).tobytes()
        min_len = min(len(a), len(b))
        head_xor = np.bitwise_xor(a[:min_len], b[:min_len]).tobytes()
        tail = b[min_len:].tobytes() if len(b) > min_len else b""
        return len(b).to_bytes(4, "little") + head_xor + tail

    @staticmethod
    def _xor_apply(base: bytes, delta: bytes) -> bytes:
        a = np.frombuffer(base, dtype=np.uint8)
        if len(delta) == len(a):
            return np.bitwise_xor(a, np.frombuffer(delta, dtype=np.uint8)).tobytes()
        target_len = int.from_bytes(delta[:4], "little")
        min_len = min(len(a), target_len)
        d_head = np.frombuffer(delta[4 : 4 + min_len], dtype=np.uint8)
        head = np.bitwise_xor(a[:min_len], d_head).tobytes()
        tail = delta[4 + min_len :] if target_len > min_len else b""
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
        data = json.loads(self.manifest_path.read_text("utf-8"))
        self.head_id = data.get("head_id")
        for nid, raw in data.get("nodes", {}).items():
            raw["world_pos"] = tuple(raw["world_pos"])
            self.nodes[nid] = SaveNode(**raw)
