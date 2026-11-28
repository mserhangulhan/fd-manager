"""
File Segment Merger.

Combines downloaded segment temp files into the final output file.
Supports integrity checking and atomic write operations.
"""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path
from typing import List, Optional, Callable

import aiofiles

logger = logging.getLogger("fdm.merger")

CHUNK_SIZE = 1024 * 1024  # 1 MiB — safe for 100 GB+ files


class FileMerger:
    """
    Merges segment temp files into a single final file using streaming I/O.
    Never loads the entire file into memory.
    """

    @staticmethod
    async def merge(
        segment_paths: List[Path],
        output_path: Path,
        expected_checksum: Optional[str] = None,
        checksum_algorithm: str = "sha256",
        on_progress: Optional[Callable[[int, int], None]] = None,
        cleanup_segments: bool = True,
    ) -> Path:
        """
        Merge segments in order into output_path.

        Args:
            segment_paths:      Ordered list of temp file paths.
            output_path:        Final output file path.
            expected_checksum:  Optional hash string to verify after merge.
            checksum_algorithm: Hash algorithm (sha256, md5, etc.).
            on_progress:        Callback(merged_bytes, total_bytes).
            cleanup_segments:   Delete temp files after successful merge.

        Returns:
            output_path after successful merge.
        """
        total_size = sum(p.stat().st_size for p in segment_paths if p.exists())
        merged = 0
        tmp_output = output_path.with_suffix(output_path.suffix + ".tmp")
        hasher = hashlib.new(checksum_algorithm) if expected_checksum else None

        logger.info(
            f"Merging {len(segment_paths)} segments → {output_path.name} "
            f"({total_size:,} bytes)"
        )

        try:
            async with aiofiles.open(tmp_output, "wb") as out_f:
                for seg_path in segment_paths:
                    if not seg_path.exists():
                        raise FileNotFoundError(f"Segment missing: {seg_path}")
                    async with aiofiles.open(seg_path, "rb") as in_f:
                        while True:
                            chunk = await in_f.read(CHUNK_SIZE)
                            if not chunk:
                                break
                            await out_f.write(chunk)
                            if hasher:
                                hasher.update(chunk)
                            merged += len(chunk)
                            if on_progress:
                                on_progress(merged, total_size)

            # Verify checksum
            if expected_checksum and hasher:
                actual = hasher.hexdigest()
                if actual.lower() != expected_checksum.lower():
                    tmp_output.unlink(missing_ok=True)
                    raise ValueError(
                        f"Checksum mismatch: expected {expected_checksum}, got {actual}"
                    )
                logger.info(f"Checksum OK ({checksum_algorithm}): {actual}")

            # Atomic rename
            if output_path.exists():
                output_path.unlink()
            tmp_output.rename(output_path)
            logger.info(f"Merge complete: {output_path}")

            if cleanup_segments:
                FileMerger.cleanup_segments(segment_paths)

            return output_path

        except Exception:
            tmp_output.unlink(missing_ok=True)
            raise

    @staticmethod
    async def compute_checksum(filepath: Path, algorithm: str = "sha256") -> str:
        """Compute the checksum of a file asynchronously (streaming)."""
        hasher = hashlib.new(algorithm)
        async with aiofiles.open(filepath, "rb") as f:
            while True:
                chunk = await f.read(CHUNK_SIZE)
                if not chunk:
                    break
                hasher.update(chunk)
        return hasher.hexdigest()

    @staticmethod
    def verify_checksum(
        filepath: Path, expected: str, algorithm: str = "sha256"
    ) -> bool:
        """Synchronously verify file checksum."""
        hasher = hashlib.new(algorithm)
        with open(filepath, "rb") as f:
            for chunk in iter(lambda: f.read(CHUNK_SIZE), b""):
                hasher.update(chunk)
        return hasher.hexdigest().lower() == expected.lower()

    @staticmethod
    def cleanup_segments(segment_paths: List[Path]):
        """Remove temp segment files."""
        for p in segment_paths:
            try:
                p.unlink(missing_ok=True)
            except OSError as e:
                logger.warning(f"Could not delete segment {p}: {e}")
