"""安全文件移动：同盘原子不覆盖移动；跨盘复制→SHA-256 校验→再删除源文件。"""

from __future__ import annotations

import errno
import hashlib
import os
import shutil
from pathlib import Path

CHUNK_SIZE = 1024 * 1024

_FALLBACK_ERRNOS = {
    errno.EPERM,
    errno.EOPNOTSUPP,
    errno.ENOSYS,
    errno.EMLINK,
    errno.EXDEV,
    errno.EACCES,
}


class MoveError(RuntimeError):
    """安全移动失败。"""


class TargetExistsError(MoveError):
    """目标已存在；绝不覆盖。"""


class _CrossDeviceLinkError(Exception):
    """同一 st_dev 但跨 bind mount / 挂载点，link/rename 返回 EXDEV。"""


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(CHUNK_SIZE), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _same_device(source: Path, target: Path) -> bool:
    return os.stat(source).st_dev == os.stat(target.parent).st_dev


def _move_no_overwrite(source: Path, target: Path) -> None:
    """原子地把 source 移动到 target，绝不覆盖已存在的 target。"""

    try:
        os.link(source, target)
    except FileExistsError as exc:
        raise TargetExistsError(f"目标已存在，拒绝覆盖: {target}") from exc
    except OSError as exc:
        if exc.errno == errno.EXDEV:
            if target.exists():
                raise TargetExistsError(f"目标已存在，拒绝覆盖: {target}") from exc
            raise _CrossDeviceLinkError(str(exc)) from exc
        if exc.errno in _FALLBACK_ERRNOS:
            if target.exists():
                raise TargetExistsError(f"目标已存在，拒绝覆盖: {target}") from exc
            try:
                os.rename(source, target)
            except FileExistsError as rename_exc:
                raise TargetExistsError(f"目标已存在，拒绝覆盖: {target}") from rename_exc
            except OSError as rename_exc:
                if rename_exc.errno == errno.EXDEV:
                    if target.exists():
                        raise TargetExistsError(f"目标已存在，拒绝覆盖: {target}") from rename_exc
                    raise _CrossDeviceLinkError(str(rename_exc)) from rename_exc
                raise MoveError(f"移动失败: {source} -> {target}: {rename_exc}") from rename_exc
            return
        raise MoveError(f"移动失败: {source} -> {target}: {exc}") from exc
    try:
        source.unlink()
    except OSError as exc:
        try:
            target.unlink()
        except OSError:
            pass
        raise MoveError(f"删除已链接的源文件失败: {source}: {exc}") from exc


def _cleanup_stale_temp_files(target: Path) -> None:
    try:
        for candidate in target.parent.glob(f".tmp-archive-*-{target.name}"):
            try:
                candidate.unlink()
            except OSError:
                continue
    except OSError:
        return


def _copy_then_delete(source: Path, target: Path, *, overwrite: bool = False) -> None:
    """跨文件系统：复制到临时文件 → 校验 SHA-256 → 原子改名 → 删除源文件。"""

    if target.exists() and not overwrite:
        raise TargetExistsError(f"目标已存在，拒绝覆盖: {target}")
    if target.exists() and not target.is_file():
        raise TargetExistsError(f"目标路径已存在且不是普通文件，拒绝覆盖: {target}")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        _cleanup_stale_temp_files(target)
        source_hash = sha256_file(source)
        temp = target.parent / f".tmp-archive-{os.getpid()}-{os.urandom(4).hex()}-{target.name}"
    except OSError as exc:
        raise MoveError(f"准备跨盘复制失败: {source} -> {target}: {exc}") from exc

    try:
        try:
            shutil.copy2(source, temp)
        except OSError as exc:
            raise MoveError(f"跨盘复制失败: {source} -> {target}: {exc}") from exc

        try:
            copied_hash = sha256_file(temp)
        except OSError as exc:
            raise MoveError(f"复制后计算 SHA-256 失败: {temp}: {exc}") from exc
        if copied_hash != source_hash:
            raise MoveError(f"SHA-256 校验失败，保留源文件: {source} -> {target}")

        if overwrite:
            if target.exists() and target.is_dir():
                raise TargetExistsError(f"目标路径是目录，拒绝覆盖: {target}")
            try:
                # 临时文件与目标在同一目录，replace 为原子覆盖；旧目标在复制校验完成前保持不动
                os.replace(temp, target)
            except OSError as exc:
                raise MoveError(f"覆盖目标文件失败: {temp} -> {target}: {exc}") from exc
        else:
            if target.exists():
                raise TargetExistsError(f"目标已存在，拒绝覆盖: {target}")
            try:
                _move_no_overwrite(temp, target)
            except _CrossDeviceLinkError as exc:
                raise MoveError(f"复制完成但临时文件归位失败: {temp} -> {target}: {exc}") from exc

        try:
            source.unlink()
        except OSError as exc:
            raise MoveError(f"目标已校验但删除源文件失败（可由恢复流程继续）: {source}: {exc}") from exc
    finally:
        if temp.exists():
            try:
                temp.unlink()
            except OSError:
                pass


def safe_move_file(
    source: Path,
    target: Path,
    *,
    verify_sha256: bool = True,
    overwrite: bool = False,
) -> None:
    """安全移动单个文件。

    - 默认绝不覆盖已存在目标；``overwrite=True`` 仅用于人工审核明确通过后覆盖同名目标文件。
    - 同文件系统：优先 hardlink + unlink（原子且不覆盖），不支持时回退检查后 rename；
      覆盖模式使用原子 replace。
    - 跨文件系统：始终复制到临时文件 → SHA-256 校验 → 原子改名/覆盖 → 删除源文件；
      校验失败时保留源文件且不触碰旧目标。``verify_sha256`` 保留作接口参数，跨盘始终校验。
    """

    if not source.is_file():
        raise MoveError(f"源文件不存在: {source}")
    if target.exists():
        if not overwrite:
            raise TargetExistsError(f"目标已存在，拒绝覆盖: {target}")
        if not target.is_file():
            raise TargetExistsError(f"目标路径已存在且不是普通文件，拒绝覆盖: {target}")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        same_device = _same_device(source, target)
    except OSError as exc:
        raise MoveError(f"移动前检查失败: {source} -> {target}: {exc}") from exc

    if same_device:
        if overwrite and target.exists():
            try:
                os.replace(source, target)
                return
            except OSError as exc:
                if exc.errno != errno.EXDEV:
                    raise MoveError(f"覆盖移动失败: {source} -> {target}: {exc}") from exc
                # 跨 bind mount 的 EXDEV：回退到复制校验覆盖
        else:
            try:
                _move_no_overwrite(source, target)
                return
            except _CrossDeviceLinkError:
                # Docker bind mount 可能 st_dev 相同但跨挂载点，rename/link 返回 EXDEV；
                # 此时必须回退到复制 → 校验 → 删除，不能直接失败。
                pass
    _copy_then_delete(source, target, overwrite=overwrite)
